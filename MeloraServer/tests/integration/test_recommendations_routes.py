"""M23b S15: `GET /api/v1/me/recommendations/home` contra `melora_ci`.

Las superficies se siembran con el rol propietario (el servidor sólo las lee). Se comprueba el orden de
Quick picks, `is_new` de «Because you played» con el cambio de semilla dentro y fuera de los 7 días, el
`null` sin conjunto, el aislamiento entre usuarios y el 401.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_artwork_chain import _album, _artist, _bounded, _track
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion

_HOME = "/api/v1/me/recommendations/home"
_EMPTY = {"quick_picks": [], "because_you_played": None}


async def _quick_picks(
    owner_engine: AsyncEngine, user_id: uuid.UUID, track_ids: list[uuid.UUID]  # noqa: F811
) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO recommendation_set (user_id, surface, generated_at) "
                "VALUES (:u, 'quick_picks', now())"
            ),
            {"u": user_id},
        )
        for position, track_id in enumerate(track_ids):
            await connection.execute(
                text(
                    "INSERT INTO recommendation_item (user_id, surface, position, track_id) "
                    "VALUES (:u, 'quick_picks', :p, :t)"
                ),
                {"u": user_id, "p": position, "t": track_id},
            )


async def _because(
    owner_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    seed_name: str,
    changed_days_ago: float,
    album_ids: list[uuid.UUID],
) -> None:
    changed_at = datetime.now(timezone.utc) - timedelta(days=changed_days_ago)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO recommendation_set (user_id, surface, seed_artist_key, seed_artist_name, "
                "seed_changed_at, generated_at) VALUES (:u, 'because_you_played', :k, :n, :c, now())"
            ),
            {"u": user_id, "k": seed_name.lower(), "n": seed_name, "c": changed_at},
        )
        for position, album_id in enumerate(album_ids):
            await connection.execute(
                text(
                    "INSERT INTO recommendation_item (user_id, surface, position, album_id) "
                    "VALUES (:u, 'because_you_played', :p, :a)"
                ),
                {"u": user_id, "p": position, "a": album_id},
            )


async def _get(client, header):
    return await _bounded(client.get(_HOME, headers=header))


async def _albums(owner_engine: AsyncEngine, count: int) -> list[uuid.UUID]:  # noqa: F811
    artist = await _artist(owner_engine)
    return [await _album(owner_engine, artist) for _ in range(count)]


async def test_sin_sesion_es_401_y_sin_datos_es_vacio(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)

    assert (await _get(client, {})).status_code == 401
    empty = await _get(client, header)
    assert empty.status_code == 200
    assert empty.json() == _EMPTY


async def test_quick_picks_salen_en_orden_de_posicion(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    tracks = [await _track(owner_engine, artist, []) for _ in range(4)]
    shuffled = [tracks[2], tracks[0], tracks[3], tracks[1]]
    await _quick_picks(owner_engine, user, shuffled)

    response = await _get(client, header)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"quick_picks", "because_you_played"}
    assert [row["track_id"] for row in body["quick_picks"]] == [str(t) for t in shuffled]
    assert [row["position"] for row in body["quick_picks"]] == [1, 2, 3, 4]
    assert body["because_you_played"] is None


async def test_because_marca_is_new_dentro_y_fuera_de_siete_dias(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header_new, user_new, _ = await _cuenta_y_sesion(client, test_db_env)
    header_old, user_old, _ = await _cuenta_y_sesion(client, test_db_env)
    albums_new = await _albums(owner_engine, 3)
    albums_old = await _albums(owner_engine, 3)
    await _because(owner_engine, user_new, "Nueva Semilla", 2, albums_new)
    await _because(owner_engine, user_old, "Vieja Semilla", 10, albums_old)

    fresh = (await _get(client, header_new)).json()["because_you_played"]
    stale = (await _get(client, header_old)).json()["because_you_played"]

    assert set(fresh) == {"seed_artist_name", "is_new", "albums"}
    assert fresh["seed_artist_name"] == "Nueva Semilla"
    assert fresh["is_new"] is True
    assert stale["seed_artist_name"] == "Vieja Semilla"
    assert stale["is_new"] is False
    assert [card["id"] for card in fresh["albums"]] == [str(a) for a in albums_new]
    assert set(fresh["albums"][0]) == {
        "id", "title", "release_date", "release_type", "edition", "total_tracks", "artwork"
    }


async def test_las_tarjetas_de_because_siguen_el_orden_de_posicion(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    albums = await _albums(owner_engine, 3)
    ordered = [albums[1], albums[2], albums[0]]
    await _because(owner_engine, user, "Semilla", 1, ordered)

    cards = (await _get(client, header)).json()["because_you_played"]["albums"]

    assert [card["id"] for card in cards] == [str(a) for a in ordered]


async def test_otro_usuario_no_ve_lo_tuyo(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header_a, user_a, _ = await _cuenta_y_sesion(client, test_db_env)
    header_b, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    track = await _track(owner_engine, artist, [])
    await _quick_picks(owner_engine, user_a, [track])
    await _because(owner_engine, user_a, "Semilla", 1, await _albums(owner_engine, 3))

    mine = await _get(client, header_a)
    theirs = await _get(client, header_b)

    assert len(mine.json()["quick_picks"]) == 1
    assert mine.json()["because_you_played"] is not None
    assert theirs.status_code == 200
    assert theirs.json() == _EMPTY
