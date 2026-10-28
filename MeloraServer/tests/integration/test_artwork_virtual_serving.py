"""D-252, S-live1b: el id virtual `V` donde la cadena sale vacía, contra `melora_ci`.

Catálogo (pista, álbum, artista) por `ArtworkServing.load` y por la página real de un álbum;
biblioteca externa por las rutas reales. Sin red: no hay proveedor de imágenes.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.media.artwork_backfill import ArtworkBackfillQueue
from melora.media.artwork_refs import ArtworkRefs
from melora.media.artwork_store import ArtworkStore
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from tests.integration.test_artwork_chain import (  # noqa: F401  (fixtures y ayudas)
    _album,
    _album_items,
    _artist,
    _artwork,
    _bounded,
    _track,
    app_engine,
    make_client,
    owner_engine,
    server,
)
from tests.integration.test_artwork_route import _clean_catalog  # noqa: F401  (autouse)
from tests.integration.test_media_audio_endpoint import _KEYRING, _cuenta_y_sesion

_TICKETS_PATH = "/api/v1/media/tickets"


def _minting_serving(app_engine: AsyncEngine) -> ArtworkServing:  # noqa: F811
    return ArtworkServing(
        ArtworkRefs(app_engine, ArtworkBackfillQueue(), lambda: _KEYRING),
        lambda: _KEYRING,
        store=ArtworkStore(app_engine),
    )


def _session_of_load() -> SimpleNamespace:
    return SimpleNamespace(user_id=uuid.uuid4(), session_id=uuid.uuid4())


def _expect_pending_virtual(element: dict, expected: uuid.UUID) -> None:
    assert element["artwork_id"] == str(expected)
    assert uuid.UUID(element["artwork_id"]).version == 8
    assert element["state"] == "pending"
    assert element["blurhash"] is None
    assert element["inherited"] == "none"
    assert element["url"] is None
    assert element["expires_at"] is None


async def test_a_bare_track_album_and_artist_get_stable_virtual_ids_without_url(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    track = await _track(owner_engine, artist, [album])

    first = await _album_items(client, header, album)
    second = await _album_items(client, header, album)

    (row,) = [item["track"] for item in first["items"]]
    _expect_pending_virtual(
        row["artwork"], virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, track)
    )
    _expect_pending_virtual(
        row["album"]["artwork"], virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, album)
    )
    _expect_pending_virtual(
        first["album"]["artwork"], virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, album)
    )
    assert second["items"][0]["track"]["artwork"] == row["artwork"]


async def test_a_bare_artist_gets_its_virtual_id_and_registers_interest(
    owner_engine, app_engine  # noqa: F811
) -> None:
    artist = await _artist(owner_engine)
    serving = _minting_serving(app_engine)
    session = _session_of_load()

    loaded = await _bounded(serving.load(session, artist_ids=[artist]))

    expected = virtual_artwork_id(_KEYRING, VirtualArtworkKind.ARTIST, artist)
    assert loaded.artists[artist].artwork_id == expected
    assert loaded.artist_artwork(artist)["url"] is None  # type: ignore[index]
    assert expected in loaded.unsettled_ids()


async def test_an_inheriting_track_is_served_as_before(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    of_album = await _artwork(owner_engine)
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist, of_album)
    await _track(owner_engine, artist, [album])

    page = await _album_items(client, header, album)

    (row,) = [item["track"] for item in page["items"]]
    assert row["artwork"]["artwork_id"] == str(of_album)
    assert row["artwork"]["inherited"] == "album"
    assert row["artwork"]["url"] is not None


async def test_the_renewal_of_a_virtual_id_never_returns_a_url(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    await _track(owner_engine, artist, [album])
    page = await _album_items(client, header, album)
    virtual_id = page["album"]["artwork"]["artwork_id"]

    response = await _bounded(
        client.post(
            _TICKETS_PATH,
            json={"items": [{"kind": "artwork", "artwork_ids": [virtual_id]}]},
            headers=header,
        )
    )

    assert response.status_code == 200, response.text
    (element,) = response.json()["artworks"]
    assert element["artwork_id"] == virtual_id
    assert element["url"] is None
    assert element["expires_at"] is None


