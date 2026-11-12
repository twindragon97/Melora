"""`GET /api/v1/server/stats` contra `melora_ci` (M24b I1, spec m24b-instance.md §2.1 y §5.1).

Los recuentos salen de `library_counts.py`: pistas con algun `audio_asset` en `available` y albumes
distintos que tengan alguna de ellas. Se siembra con el rol propietario (la app solo lee catalogo).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from tests.integration.seed_playback import enlazar, insertar_asset, insertar_pista, vaciar_catalogo
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_PATH = "/api/v1/server/stats"
_BODY_KEYS = {"server_version", "track_count", "album_count", "disk"}
_DISK_KEYS = {"free_bytes", "total_bytes", "measured_at"}


@pytest.fixture(autouse=True)
async def _empty_catalog(env: _Env) -> None:
    await vaciar_catalogo(env.settings)


async def _track_with_assets(env: _Env, *states: str) -> uuid.UUID:
    """Una pista con un asset por cada estado dado (el primero es el primario)."""
    async with env.owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
        for index, state in enumerate(states):
            asset_id = await insertar_asset(connection, state=state)
            await enlazar(
                connection, track_id, asset_id, is_primary=index == 0, bound_at=datetime.now(timezone.utc)
            )
    return track_id


async def _album_of(env: _Env, *track_ids: uuid.UUID) -> uuid.UUID:
    album_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        artist_id = (await connection.execute(text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_ids[0]})).scalar_one()
        await connection.execute(
            text(
                "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, "
                "release_type, edition, total_tracks, normalizer_version, created_at) "
                "VALUES (:id, 'Album', 'album', :a, NULL, 'album', 'standard', NULL, 1, now())"
            ),
            {"id": album_id, "a": artist_id},
        )
        for position, track_id in enumerate(track_ids, start=1):
            await connection.execute(
                text(
                    "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                    "VALUES (:album, :track, 1, :position)"
                ),
                {"album": album_id, "track": track_id, "position": position},
            )
    return album_id


async def _stats(client: httpx.AsyncClient, account: _Account) -> dict:
    response = await client.get(_PATH, headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def test_track_count_only_counts_tracks_with_an_available_asset_once(
    env: _Env, client: httpx.AsyncClient
) -> None:
    listener = await _account(env, "listener")
    await _track_with_assets(env, "available")
    await _track_with_assets(env, "quarantined")
    await _track_with_assets(env, "validating", "downloading")
    await _track_with_assets(env, "available", "available")

    body = await _stats(client, listener)

    assert body["track_count"] == 2


async def test_album_count_only_counts_albums_with_an_available_track(
    env: _Env, client: httpx.AsyncClient
) -> None:
    listener = await _account(env, "listener")
    available = await _track_with_assets(env, "available")
    available_too = await _track_with_assets(env, "available")
    dead = await _track_with_assets(env, "quarantined")
    await _album_of(env, available, available_too)  # un album con dos pistas disponibles: cuenta una vez
    await _album_of(env, dead)  # ninguna pista disponible: no cuenta

    body = await _stats(client, listener)

    assert body["track_count"] == 2
    assert body["album_count"] == 1


async def test_an_available_track_without_album_counts_as_track_but_not_as_album(
    env: _Env, client: httpx.AsyncClient
) -> None:
    listener = await _account(env, "listener")
    await _track_with_assets(env, "available")

    body = await _stats(client, listener)

    assert body["track_count"] == 1
    assert body["album_count"] == 0


async def test_the_body_is_closed_and_carries_no_user_id(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")
    other = await _account(env, "admin")
    await _track_with_assets(env, "available")

    response = await client.get(_PATH, headers=listener.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _BODY_KEYS
    if body["disk"] is not None:
        assert set(body["disk"]) == _DISK_KEYS
    assert str(listener.user_id) not in response.text
    assert str(other.user_id) not in response.text
