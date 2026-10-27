"""M27 T5: la cadena de carátulas en las consultas reales (S8a, S8b, S8c, S9a) contra `melora_ci`.

Pista -> álbum -> artista, `permanently_unavailable` saltado, alias resuelto a la
superviviente, álbum fijado, `touch` con su guarda de un día y, sobre todo, que el
número de sentencias **no depende del número de filas** (sin N+1). Lo de las rutas va
por la página real de un álbum; lo externo y el recuento, por `ArtworkServing.load`
con el mismo motor de `melora_app` que usa la aplicación. Sin red: no hay proveedor.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.media.artwork_refs import ArtworkRefs
from melora.media.artwork_store import ArtworkStore, SourceRef
from melora.media.ticket import (
    ARTWORK_PROFILE,
    MediaResource,
    MediaTicketClaims,
    verify_media_ticket,
)
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    _artwork_row,
    _count,
    _public_url,
    _seed,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_artwork_route import (  # noqa: F401  (fixtures y ayudas de T2)
    _clean_catalog,
    make_client,
)
from tests.integration.test_media_audio_endpoint import _KEYRING, _cuenta_y_sesion

TIMEOUT_SECONDS = 30.0
_BLURHASH = "LEHV6nWB2yk8pyo0adR*.7kCMdnj"


async def _bounded[T](awaitable) -> T:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


# --- sembrado ----------------------------------------------------------------------------


async def _artwork(owner_engine: AsyncEngine, **columns) -> uuid.UUID:  # noqa: F811
    return await _seed(owner_engine, uuid.uuid4().hex, **columns)


async def _artist(owner_engine: AsyncEngine, artwork_id: uuid.UUID | None = None) -> uuid.UUID:  # noqa: F811
    artist_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO artist (id, name, name_normalized, disambiguation, "
                "normalizer_version, created_at, artwork_id) "
                "VALUES (:id, :name, :name, NULL, 1, now(), :artwork_id)"
            ),
            {"id": artist_id, "name": f"artista {artist_id.hex[:8]}", "artwork_id": artwork_id},
        )
    return artist_id


async def _album(
    owner_engine: AsyncEngine,  # noqa: F811
    artist_id: uuid.UUID,
    artwork_id: uuid.UUID | None = None,
    release_date: dt.date | None = None,
) -> uuid.UUID:
    album_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                "release_date, release_type, edition, total_tracks, normalizer_version, "
                "created_at, artwork_id) "
                "VALUES (:id, :title, :title, :artist, :release_date, 'album', 'standard', "
                "NULL, 1, now(), :artwork_id)"
            ),
            {
                "id": album_id,
                "title": f"album {album_id.hex[:8]}",
                "artist": artist_id,
                "release_date": release_date,
                "artwork_id": artwork_id,
            },
        )
    return album_id


async def _track(
    owner_engine: AsyncEngine,  # noqa: F811
    artist_id: uuid.UUID,
    album_ids: list[uuid.UUID],
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    track_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
                "remaster_year, is_official_audio, variant_key, normalizer_version, "
                "merged_into_id, created_at, artwork_id) "
                "VALUES (:id, 'Pista', 'pista', :artist, 200000, NULL, 'original', "
                "'explicit', '', NULL, true, :variant_key, 1, NULL, now(), :artwork_id)"
            ),
            {
                "id": track_id,
                "artist": artist_id,
                "variant_key": uuid.uuid4().hex,
                "artwork_id": artwork_id,
            },
        )
        for album_id in album_ids:
            await connection.execute(
                text(
                    "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                    "VALUES (:album, :track, 1, :position)"
                ),
                {"album": album_id, "track": track_id, "position": uuid.uuid4().int % 1000000 + 1},
            )
    return track_id


async def _album_items(client: httpx.AsyncClient, header: dict, album_id: uuid.UUID) -> dict:
    response = await _bounded(client.get(f"/api/v1/albums/{album_id}", headers=header))
    assert response.status_code == 200, response.text
    return response.json()


def _track_object(item: dict) -> dict:
    return item["track"]


def _serving(app_engine: AsyncEngine) -> ArtworkServing:  # noqa: F811
    return ArtworkServing(
        ArtworkRefs(app_engine), lambda: _KEYRING, store=ArtworkStore(app_engine)
    )


def _session() -> SimpleNamespace:
    return SimpleNamespace(user_id=uuid.uuid4(), session_id=uuid.uuid4())


class _StatementCounter:
    """Cuenta las sentencias que ejecuta un motor mientras está dentro del `with`."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._sync_engine = engine.sync_engine
        self.statements: list[str] = []

    def _on_execute(self, _connection, _cursor, statement, *_rest) -> None:
        self.statements.append(statement)

    def __enter__(self) -> _StatementCounter:
        event.listen(self._sync_engine, "before_cursor_execute", self._on_execute)
        return self

    def __exit__(self, *_exc) -> None:
        event.remove(self._sync_engine, "before_cursor_execute", self._on_execute)


# --- 1. herencia por una ruta real ---------------------------------------------------------


async def test_the_album_page_inherits_track_then_album_then_artist_then_null(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    own = await _artwork(owner_engine)
    of_album = await _artwork(owner_engine)
    of_artist = await _artwork(owner_engine)
    other_artist_art = await _artwork(owner_engine)

    artist_with_art = await _artist(owner_engine, of_artist)
    album_with_art = await _album(owner_engine, artist_with_art, of_album)
    own_track = await _track(owner_engine, artist_with_art, [album_with_art], own)
    inheriting_album = await _track(owner_engine, artist_with_art, [album_with_art])

    artist_b = await _artist(owner_engine, other_artist_art)
    bare_album = await _album(owner_engine, artist_b)
    inheriting_artist = await _track(owner_engine, artist_b, [bare_album])

    artist_c = await _artist(owner_engine)
    nothing_album = await _album(owner_engine, artist_c)
    nothing_track = await _track(owner_engine, artist_c, [nothing_album])

    page = await _album_items(client, header, album_with_art)
    by_id = {item["track"]["id"]: item["track"] for item in page["items"]}
    assert by_id[str(own_track)]["artwork"]["artwork_id"] == str(own)
    assert by_id[str(own_track)]["artwork"]["inherited"] == "none"
    assert by_id[str(inheriting_album)]["artwork"]["artwork_id"] == str(of_album)
    assert by_id[str(inheriting_album)]["artwork"]["inherited"] == "album"
    assert page["album"]["artwork"]["artwork_id"] == str(of_album)
    assert page["album"]["artwork"]["inherited"] == "none"

    page_b = await _album_items(client, header, bare_album)
    (row_b,) = [item["track"] for item in page_b["items"]]
    assert row_b["id"] == str(inheriting_artist)
    assert row_b["artwork"]["artwork_id"] == str(other_artist_art)
    assert row_b["artwork"]["inherited"] == "artist"
    assert page_b["album"]["artwork"]["artwork_id"] == str(other_artist_art)
    assert page_b["album"]["artwork"]["inherited"] == "artist"

    page_c = await _album_items(client, header, nothing_album)
    (row_c,) = [item["track"] for item in page_c["items"]]
    assert row_c["id"] == str(nothing_track)
    # D-252: sin cadena no sale `null` sino un `V` pendiente (v8) sin URL.
    for element in (row_c["artwork"], row_c["album"]["artwork"], page_c["album"]["artwork"]):
        assert uuid.UUID(element["artwork_id"]).version == 8
        assert (element["state"], element["url"], element["expires_at"]) == ("pending", None, None)


# --- 2. permanently_unavailable saltado ----------------------------------------------------


async def test_a_permanently_unavailable_link_is_skipped_for_the_next_one(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    lost = await _artwork(owner_engine, state="permanently_unavailable")
    of_album = await _artwork(owner_engine)
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist, of_album)
    track = await _track(owner_engine, artist, [album], lost)

    page = await _album_items(client, header, album)

    (row,) = [item["track"] for item in page["items"]]
    assert row["id"] == str(track)
    assert row["artwork"]["artwork_id"] == str(of_album)
    assert row["artwork"]["inherited"] == "album"
    assert row["artwork"]["state"] != "unavailable"


async def test_when_every_link_is_unavailable_the_first_one_comes_out_as_unavailable_without_url(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    lost_track = await _artwork(owner_engine, state="permanently_unavailable")
    lost_album = await _artwork(owner_engine, state="permanently_unavailable")
    lost_artist = await _artwork(owner_engine, state="permanently_unavailable")
    artist = await _artist(owner_engine, lost_artist)
    album = await _album(owner_engine, artist, lost_album)
    await _track(owner_engine, artist, [album], lost_track)

    page = await _album_items(client, header, album)

    (row,) = [item["track"] for item in page["items"]]
    assert row["artwork"]["artwork_id"] == str(lost_track)
    assert row["artwork"]["inherited"] == "none"
    assert row["artwork"]["state"] == "unavailable"
    assert row["artwork"]["url"] is None
    assert row["artwork"]["expires_at"] is None


# --- 3. alias ------------------------------------------------------------------------------


async def test_a_track_pointing_at_an_alias_gets_the_survivors_state_blurhash_and_ticket(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user_id, session_id = await _cuenta_y_sesion(client, test_db_env)
    survivor = await _artwork(owner_engine, state="pending", blurhash=_BLURHASH)
    alias = await _artwork(owner_engine, merged_into_id=survivor)
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    await _track(owner_engine, artist, [album], alias)

    page = await _album_items(client, header, album)

    (row,) = [item["track"] for item in page["items"]]
    element = row["artwork"]
    assert element["artwork_id"] == str(survivor)
    assert element["blurhash"] == _BLURHASH
    assert str(alias) not in element["url"]
    ticket = unquote(element["url"].split("ticket=")[1])
    claims = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(survivor),
        expected_profile=ARTWORK_PROFILE,
        now=dt.datetime.now(dt.timezone.utc),
    )
    assert isinstance(claims, MediaTicketClaims)
    assert (claims.user_id, claims.session_id) == (user_id, session_id)


# --- 4. álbum fijado -----------------------------------------------------------------------


async def test_a_track_on_two_albums_carries_the_artwork_of_the_album_being_viewed(
    make_client, test_db_env, owner_engine, app_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    art_old = await _artwork(owner_engine)
    art_new = await _artwork(owner_engine)
    artist = await _artist(owner_engine)
    older = await _album(owner_engine, artist, art_old, dt.date(2001, 1, 1))
    newer = await _album(owner_engine, artist, art_new, dt.date(2020, 1, 1))
    track = await _track(owner_engine, artist, [older, newer])

    page = await _album_items(client, header, newer)

    (row,) = [item["track"] for item in page["items"]]
    assert row["artwork"]["artwork_id"] == str(art_new)
    assert row["album"]["artwork"]["artwork_id"] == str(art_new)
    unpinned = await _bounded(ArtworkRefs(app_engine).resolve_for_tracks([track]))
    assert unpinned[track].album.artwork_id == art_old


# --- 5. sin N+1 ----------------------------------------------------------------------------


async def _seed_catalog(owner_engine: AsyncEngine, rows: int):  # noqa: F811
    track_ids, album_ids, artist_ids = [], [], []
    for index in range(rows):
        artist = await _artist(owner_engine, await _artwork(owner_engine))
        album = await _album(owner_engine, artist, await _artwork(owner_engine))
        own = await _artwork(owner_engine) if index % 2 == 0 else None
        track_ids.append(await _track(owner_engine, artist, [album], own))
        album_ids.append(album)
        artist_ids.append(artist)
    return track_ids, album_ids, artist_ids


async def _statements_of_load(app_engine: AsyncEngine, **arguments) -> int:  # noqa: F811
    serving = _serving(app_engine)
    await _bounded(serving.load(_session(), **arguments))  # calienta la conexión
    with _StatementCounter(app_engine) as counter:
        await _bounded(serving.load(_session(), **arguments))
    return len(counter.statements)


async def test_the_catalog_statement_count_does_not_depend_on_the_number_of_rows(
    owner_engine, app_engine  # noqa: F811
) -> None:
    one = await _seed_catalog(owner_engine, 1)
    many = await _seed_catalog(owner_engine, 50)

    with_one = await _statements_of_load(
        app_engine, track_ids=one[0], album_ids=one[1], artist_ids=one[2]
    )
    with_fifty = await _statements_of_load(
        app_engine, track_ids=many[0], album_ids=many[1], artist_ids=many[2]
    )

    assert with_one == with_fifty
    assert with_one == 3  # una consulta por tipo de entidad


async def test_the_external_statement_count_does_not_depend_on_the_number_of_rows(
    owner_engine, app_engine  # noqa: F811
) -> None:
    def sources(count: int, prefix: str) -> list[SourceRef | None]:
        return [SourceRef(url=_public_url(f"{prefix}{i}"), kind="cover") for i in range(count)]

    with_one = await _statements_of_load(app_engine, external_sources=sources(1, "uno"))
    with_fifty = await _statements_of_load(app_engine, external_sources=sources(50, "muchos"))

    assert with_one == with_fifty


# --- 6. externo (S9a) ----------------------------------------------------------------------


async def test_an_external_image_is_registered_once_and_reused_by_a_second_request(
    owner_engine, app_engine  # noqa: F811
) -> None:
    serving = _serving(app_engine)
    images = [SourceRef(url=_public_url("externa"), kind="cover")]

    first = await _bounded(serving.load(_session(), external_sources=images))
    rows_after_first = await _count(owner_engine, "artwork")
    second = await _bounded(serving.load(_session(), external_sources=images))

    assert len(first.external) == 1
    assert {ref.artwork_id for ref in second.external.values()} == {
        ref.artwork_id for ref in first.external.values()
    }
    assert rows_after_first == 1
    assert await _count(owner_engine, "artwork") == 1
    assert await _count(owner_engine, "artwork_source") == 1


async def test_an_external_image_whose_row_became_an_alias_resolves_to_the_survivor(
    owner_engine, app_engine  # noqa: F811
) -> None:
    serving = _serving(app_engine)
    images = [SourceRef(url=_public_url("fusionada"), kind="cover")]
    registered = await _bounded(serving.load(_session(), external_sources=images))
    (alias_ref,) = registered.external.values()
    survivor = await _artwork(owner_engine, state="pending", blurhash=_BLURHASH)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET merged_into_id = :survivor WHERE id = :alias"),
            {"survivor": survivor, "alias": alias_ref.artwork_id},
        )

    again = await _bounded(serving.load(_session(), external_sources=images))

    (resolved,) = again.external.values()
    assert resolved.artwork_id == survivor
    assert resolved.blurhash == _BLURHASH


# --- 7. touch ------------------------------------------------------------------------------


async def test_touch_updates_last_accessed_at_once_for_the_served_ids_and_respects_the_day_guard(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    now = dt.datetime.now(dt.timezone.utc)
    stale = await _artwork(owner_engine, last_accessed_at=now - dt.timedelta(days=3))
    recent_when = now - dt.timedelta(hours=2)
    recent = await _artwork(owner_engine, last_accessed_at=recent_when)
    untouched = await _artwork(owner_engine, last_accessed_at=now - dt.timedelta(days=3))
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist, recent)
    await _track(owner_engine, artist, [album], stale)

    await _album_items(client, header, album)

    stale_row = await _artwork_row(owner_engine, stale)
    assert stale_row["last_accessed_at"] > now - dt.timedelta(minutes=1)
    assert (await _artwork_row(owner_engine, recent))["last_accessed_at"] == recent_when
    assert (await _artwork_row(owner_engine, untouched))["last_accessed_at"] < now - dt.timedelta(
        days=2
    )
