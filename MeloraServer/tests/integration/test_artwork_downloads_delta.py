"""M27 T6: la carátula en «mis descargas» y su delta de tiempo real, contra PostgreSQL real.

Cubre S9c de punta a punta: el lote externo registra la carátula del álbum y guarda su id en
el jsonb de cada item; `GET /me/downloads` la emite firmada para la sesión y **sin** el
`artwork_id` crudo; y el delta no ve la renovación de un ticket (cada firma lleva un nonce)
pero sí un cambio de `blurhash`.

El hub retiene las filas sin firmar y cada stream firma las suyas (`routes/events.py`); aquí
se firman las dos lecturas con relojes distintos para que las URL difieran, que es lo que
`compute_delta` tiene que ignorar.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.interfaces.http.download_artwork import sign_row_bodies
from melora.interfaces.http.downloads_feed_reader import DownloadsFeedReader
from melora.media.artwork_refs import ArtworkRefs, ArtworkSigner
from melora.media.ticket import MediaResource, MediaTicketClaims, verify_media_ticket
from melora.platform.config import Settings
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack, ImageRef
from melora.realtime.downloads_delta import RowsDelta, compute_delta
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    _public_url,
    _seed,
    app_engine,
    owner_engine,
)
from tests.integration.test_bulk_download_service import _TRUNCATE, _owner_execute
from tests.integration.test_bulk_downloads_http import (
    _BROWSE_ID,
    _BULKS,
    _DOWNLOADS,
    _FakeProvider,
    _bulk_body,
    _insert_bulk,
    _insert_item,
)
from tests.integration.test_media_audio_endpoint import _KEYRING, _cuenta_y_sesion

pytestmark = pytest.mark.asyncio

TIMEOUT_SECONDS = 20.0
_SECTION_KEYS = {"artwork_id", "state", "blurhash", "inherited", "url", "expires_at"}
_BLURHASH = "LEHV6nWB2yk8pyo0adR*.7kCMdnj"
_TRACK_COUNT = 2


@pytest.fixture(autouse=True)
async def _clean(owner_engine: AsyncEngine, test_db_env: Settings):  # noqa: F811
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


@dataclass(frozen=True)
class _Session:
    client: httpx.AsyncClient
    header: dict[str, str]
    user_id: uuid.UUID
    session_id: uuid.UUID


@pytest.fixture
async def session(test_db_env: Settings, tmp_path: Path) -> AsyncIterator[_Session]:
    candidates = tuple(
        CandidateTrack(
            video_id=f"vid{index:08d}", title=f"Pista {index}",
            artists=(ArtistRef("Grupo Externo"),), album_title="Disco Externo",
            duration_s=180, video_type="MUSIC_VIDEO_TYPE_ATV",
        )
        for index in range(_TRACK_COUNT)
    )
    album = AlbumDetail(
        browse_id=_BROWSE_ID, title="Disco Externo", artists=(ArtistRef("Grupo Externo"),),
        year=2020, tracks=candidates,
        images=(ImageRef(_public_url("album-cover"), 544, 544),),
    )
    app = create_app(
        settings=test_db_env, keyring=_KEYRING, media_root=tmp_path,
        artwork_root=tmp_path / "artwork",
        catalog_provider_factory=lambda: _FakeProvider(album),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        header, user_id, session_id = await _cuenta_y_sesion(client, test_db_env)
        yield _Session(client, header, user_id, session_id)
    await app.state.login_service.aclose()


async def _bounded[T](awaitable) -> T:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


async def _create_external_album_bulk(session: _Session) -> None:
    response = await _bounded(
        session.client.post(
            _BULKS, headers=session.header,
            json=_bulk_body("external_album", _BROWSE_ID, acknowledge=True),
        )
    )
    assert response.status_code == 201, response.text


async def _stored_snapshots(owner_engine: AsyncEngine) -> list[dict]:
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT display_snapshot FROM bulk_download_item ORDER BY position")
        )
        return [row[0] for row in result.all()]


async def _get_rows(session: _Session) -> list[dict]:
    response = await _bounded(
        session.client.get(f"{_DOWNLOADS}?view=rows", headers=session.header)
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _signed(rows: Mapping, session: _Session, now: datetime) -> dict:
    """Lo que vería un stream con esta sesión en `now`: las filas del hub, firmadas."""
    signer = ArtworkSigner(
        user_id=session.user_id, session_id=session.session_id, keyring=_KEYRING, now=now
    )
    return {key: sign_row_bodies([body], signer)[0] for key, body in rows.items()}


async def _read_hub_rows(reader: DownloadsFeedReader, user_id: uuid.UUID, previous: Mapping) -> dict:
    reading = await _bounded(
        reader.read_user(user_id, previous_rows=previous, previous_bulk_ids=[])
    )
    return dict(reading.rows)


def _artwork_of(body: Mapping) -> Mapping:
    return body["display_snapshot"]["artwork"]


# --- 1 y 2. el lote guarda el id y la ruta lo emite firmado -----------------------------


async def test_a_bulk_of_an_external_album_stores_the_artwork_id_and_the_route_signs_it(
    session: _Session, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    await _create_external_album_bulk(session)

    snapshots = await _stored_snapshots(owner_engine)
    assert len(snapshots) == _TRACK_COUNT
    stored_ids = {snapshot["artwork_id"] for snapshot in snapshots}
    assert len(stored_ids) == 1
    (artwork_id,) = stored_ids
    assert uuid.UUID(artwork_id)

    rows = await _get_rows(session)

    assert len(rows) == _TRACK_COUNT
    for row in rows:
        assert "artwork_id" not in row["display_snapshot"]
        artwork = row["display_snapshot"]["artwork"]
        assert set(artwork) == _SECTION_KEYS
        assert artwork["artwork_id"] == artwork_id
        assert artwork["url"] and artwork["expires_at"].endswith("Z")
        ticket = parse_qs(urlparse(artwork["url"]).query)["ticket"][0]
        claims = verify_media_ticket(
            _KEYRING, ticket, expected_resource=MediaResource.ARTWORK,
            expected_resource_id=artwork_id, expected_profile="p3", now=datetime.now(timezone.utc),
        )
        assert isinstance(claims, MediaTicketClaims), claims
        assert (claims.user_id, claims.session_id) == (session.user_id, session.session_id)


# --- 3 y 4. el delta ---------------------------------------------------------------------


async def test_two_reads_without_changes_give_an_empty_delta_and_a_blurhash_change_gives_an_upsert(
    session: _Session, app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    await _create_external_album_bulk(session)
    (artwork_id,) = {snapshot["artwork_id"] for snapshot in await _stored_snapshots(owner_engine)}
    reader = DownloadsFeedReader(app_engine, None, ArtworkRefs(app_engine))
    start = datetime.now(timezone.utc)

    first_hub = await _read_hub_rows(reader, session.user_id, {})
    second_hub = await _read_hub_rows(reader, session.user_id, first_hub)
    first = _signed(first_hub, session, start)
    second = _signed(second_hub, session, start + timedelta(minutes=5))

    assert first.keys() == second.keys() and len(first) == _TRACK_COUNT
    # Sin esto la prueba no demuestra nada: las URL tienen que ser distintas.
    assert all(_artwork_of(first[key])["url"] != _artwork_of(second[key])["url"] for key in first)
    assert all("artwork_id" not in body["display_snapshot"] for body in second.values())
    assert compute_delta(first, second, {}).is_empty

    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET blurhash = :blurhash WHERE id = :id"),
            {"blurhash": _BLURHASH, "id": uuid.UUID(artwork_id)},
        )
    third_hub = await _read_hub_rows(reader, session.user_id, second_hub)
    third = _signed(third_hub, session, start + timedelta(minutes=10))

    delta: RowsDelta = compute_delta(second, third, {})

    assert len(delta.upserts) == _TRACK_COUNT and delta.removed == []
    for body in delta.upserts:
        assert _artwork_of(body)["blurhash"] == _BLURHASH
        assert "artwork_id" not in body["display_snapshot"]


# --- 5. alias ----------------------------------------------------------------------------


async def test_an_item_whose_stored_id_is_an_alias_gets_the_survivors_object(
    session: _Session, app_engine: AsyncEngine, owner_engine: AsyncEngine, test_db_env: Settings  # noqa: F811
) -> None:
    survivor_id = await _seed(owner_engine, "superviviente", blurhash=_BLURHASH)
    alias_id = await _seed(owner_engine, "alias")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET merged_into_id = :survivor WHERE id = :alias"),
            {"survivor": survivor_id, "alias": alias_id},
        )
    bulk_id = await _insert_bulk(
        test_db_env, session.user_id, source_kind="external_album", source_ref="MPREb_alias"
    )
    snapshot = {
        "title": "Con alias", "artists": ["Grupo"], "duration": 1000, "thumbnail": None,
        "artwork_id": str(alias_id),
    }
    await _insert_item(
        test_db_env, bulk_id, 0, state="deferred", deferred_reason="daily_cap",
        external_video_id="vidalias0001", display_snapshot=snapshot,
    )

    (row,) = await _get_rows(session)

    artwork = row["display_snapshot"]["artwork"]
    assert artwork["artwork_id"] == str(survivor_id)
    assert artwork["blurhash"] == _BLURHASH
    assert "artwork_id" not in row["display_snapshot"]
    assert json.loads(json.dumps(artwork)) == artwork
