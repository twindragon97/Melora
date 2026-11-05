"""M23b S14: `GET /api/v1/me/mixes` y `GET /api/v1/me/mixes/{id}` contra `melora_ci`.

Los mixes y sus pistas se siembran con el rol propietario (el servidor sólo los lee). Se
comprueba el orden, los 3 artistas, las teselas (0, 1 y 4 con la forma de una playlist),
que las filas del detalle son las del detalle de playlist, el aislamiento entre usuarios
(un `404` idéntico para ajeno e inexistente) y que sólo cuenta la generación vigente.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_artwork_chain import _artist, _bounded, _track
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_playlist_mosaic_tiles import _playlist, _valid_artwork

_MIXES = "/api/v1/me/mixes"
_PLAYLISTS = "/api/v1/me/playlists"


async def _mix(
    owner_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    kind: str,
    slot: int,
    generations: dict[int, list[uuid.UUID]],
    current: int,
) -> uuid.UUID:
    """Un mix con las pistas de cada generación en orden de posición."""
    mix_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, "
                "is_filling, next_due_at) VALUES (:id, :u, :k, :s, :g, :at, false, now())"
            ),
            {
                "id": mix_id,
                "u": user_id,
                "k": kind,
                "s": slot,
                "g": current,
                "at": datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc),
            },
        )
        for generation, track_ids in generations.items():
            for position, track_id in enumerate(track_ids):
                await connection.execute(
                    text(
                        "INSERT INTO mix_item (mix_id, generation, position, track_id) "
                        "VALUES (:m, :g, :p, :t)"
                    ),
                    {"m": mix_id, "g": generation, "p": position, "t": track_id},
                )
    return mix_id


async def _artist_name(owner_engine: AsyncEngine, artist_id: uuid.UUID) -> str:  # noqa: F811
    async with owner_engine.connect() as connection:
        return (
            await connection.execute(text("SELECT name FROM artist WHERE id = :a"), {"a": artist_id})
        ).scalar_one()


async def _plain_track(owner_engine: AsyncEngine) -> uuid.UUID:  # noqa: F811
    return await _track(owner_engine, await _artist(owner_engine), [])


async def _get(client, header, path):
    return await _bounded(client.get(path, headers=header))


async def _by_id(client, header) -> dict[str, dict]:
    response = await _get(client, header, _MIXES)
    assert response.status_code == 200, response.text
    return {mix["id"]: mix for mix in response.json()["mixes"]}


async def test_sin_sesion_es_401_y_sin_mixes_es_lista_vacia(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)

    assert (await _get(client, {}, _MIXES)).status_code == 401
    assert (await _get(client, {}, f"{_MIXES}/{uuid.uuid4()}")).status_code == 401

    empty = await _get(client, header, _MIXES)
    assert empty.status_code == 200
    assert empty.json() == {"mixes": []}


async def test_el_orden_es_daily_por_slot_despues_discovery_y_deep_cuts(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    track = await _plain_track(owner_engine)
    # Se siembran desordenados a propósito.
    deep = await _mix(owner_engine, user, "deep_cuts", 0, {1: [track]}, 1)
    daily3 = await _mix(owner_engine, user, "daily", 3, {1: [track]}, 1)
    discovery = await _mix(owner_engine, user, "discovery", 0, {1: [track]}, 1)
    daily1 = await _mix(owner_engine, user, "daily", 1, {1: [track]}, 1)

    response = await _get(client, header, _MIXES)

    assert response.status_code == 200
    mixes = response.json()["mixes"]
    assert [mix["id"] for mix in mixes] == [str(i) for i in (daily1, daily3, discovery, deep)]
    assert [(mix["kind"], mix["slot"]) for mix in mixes] == [
        ("daily", 1),
        ("daily", 3),
        ("discovery", 0),
        ("deep_cuts", 0),
    ]
    assert set(mixes[0]) == {
        "id", "kind", "slot", "generated_at", "item_count", "artist_names", "artwork",
        "title", "seed", "origin", "is_filling",
    }
    assert mixes[0]["title"] is None and mixes[0]["seed"] is None
    assert mixes[0]["origin"] == "system" and mixes[0]["is_filling"] is False
    assert mixes[0]["generated_at"].startswith("2026-11-01T10:00:00")
    assert mixes[0]["item_count"] == 1


async def test_artist_names_son_los_tres_mas_presentes_y_el_empate_lo_gana_el_primero(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    a, b, c, d = [await _artist(owner_engine) for _ in range(4)]
    plays = [d, a, b, c, a, b, a]  # a:3, b:2, c:1, d:1 (d suena antes que c)
    tracks = [await _track(owner_engine, artist, []) for artist in plays]
    mix = await _mix(owner_engine, user, "discovery", 0, {1: tracks}, 1)

    listed = (await _by_id(client, header))[str(mix)]
    detail = await _get(client, header, f"{_MIXES}/{mix}")

    expected = [await _artist_name(owner_engine, artist) for artist in (a, b, d)]
    assert listed["artist_names"] == expected
    assert listed["item_count"] == 7
    assert detail.json()["artist_names"] == expected


async def test_artwork_tiene_0_1_o_4_teselas_con_la_forma_de_playlist(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    arts = [await _valid_artwork(owner_engine) for _ in range(4)]
    covered = [await _track(owner_engine, artist, [], art) for art in arts]
    bare = [await _plain_track(owner_engine)]
    zero = await _mix(owner_engine, user, "daily", 1, {1: bare}, 1)
    one = await _mix(owner_engine, user, "daily", 2, {1: covered[:3]}, 1)
    four = await _mix(owner_engine, user, "daily", 3, {1: covered}, 1)
    playlist = await _playlist(owner_engine, user, covered)

    listed = await _by_id(client, header)
    playlists = await _get(client, header, _PLAYLISTS)
    playlist_tiles = next(
        item["artwork_tiles"] for item in playlists.json()["items"] if item["id"] == str(playlist)
    )

    assert listed[str(zero)]["artwork"] == []
    assert [tile["artwork_id"] for tile in listed[str(one)]["artwork"]] == [str(arts[0])]
    assert [tile["artwork_id"] for tile in listed[str(four)]["artwork"]] == [str(a) for a in arts]
    assert len(playlist_tiles) == 4
    # Misma forma que una tesela de playlist (mismas claves, mismo ticket firmado).
    assert [set(tile) for tile in listed[str(four)]["artwork"]] == [set(t) for t in playlist_tiles]
    assert all(tile["url"] for tile in listed[str(four)]["artwork"])


async def test_las_filas_del_detalle_son_las_del_detalle_de_playlist(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = [await _plain_track(owner_engine) for _ in range(3)]
    mix = await _mix(owner_engine, user, "discovery", 0, {1: tracks}, 1)
    playlist = await _playlist(owner_engine, user, tracks)

    detail = await _get(client, header, f"{_MIXES}/{mix}")
    listed = await _get(client, header, f"{_PLAYLISTS}/{playlist}")

    assert detail.status_code == 200, detail.text
    items = detail.json()["items"]
    playlist_rows = [item["row"] for item in listed.json()["items"]]
    assert [row["track_id"] for row in items] == [str(t) for t in tracks]
    assert [row["position"] for row in items] == [1, 2, 3]
    assert len({row["item_id"] for row in items}) == 3
    for row, playlist_row in zip(items, playlist_rows, strict=True):
        assert set(row) == set(playlist_row)
        ignored = {"item_id"}
        assert {k: v for k, v in row.items() if k not in ignored} == {
            k: v for k, v in playlist_row.items() if k not in ignored
        }


async def test_un_mix_ajeno_y_uno_inexistente_dan_el_mismo_404_y_la_lista_no_lo_incluye(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header_a, user_a, _ = await _cuenta_y_sesion(client, test_db_env)
    header_b, user_b, _ = await _cuenta_y_sesion(client, test_db_env)
    track = await _plain_track(owner_engine)
    mine = await _mix(owner_engine, user_a, "discovery", 0, {1: [track]}, 1)

    foreign = await _get(client, header_b, f"{_MIXES}/{mine}")
    missing = await _get(client, header_b, f"{_MIXES}/{uuid.uuid4()}")

    assert foreign.status_code == missing.status_code == 404
    fields = ("title", "code", "detail", "status")
    assert {k: foreign.json().get(k) for k in fields} == {k: missing.json().get(k) for k in fields}
    assert (await _by_id(client, header_b)) == {}
    assert str(mine) in await _by_id(client, header_a)
    assert (await _get(client, header_a, f"{_MIXES}/{mine}")).status_code == 200


async def test_solo_cuenta_la_generacion_vigente(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist_old = await _artist(owner_engine)
    artist_new = await _artist(owner_engine)
    old_art = await _valid_artwork(owner_engine)
    new_art = await _valid_artwork(owner_engine)
    old_tracks = [await _track(owner_engine, artist_old, [], old_art) for _ in range(4)]
    new_tracks = [await _track(owner_engine, artist_new, [], new_art) for _ in range(2)]
    mix = await _mix(owner_engine, user, "daily", 1, {1: old_tracks, 2: new_tracks}, 2)

    listed = (await _by_id(client, header))[str(mix)]
    detail = (await _get(client, header, f"{_MIXES}/{mix}")).json()

    assert listed["item_count"] == 2
    assert listed["artist_names"] == [await _artist_name(owner_engine, artist_new)]
    assert [tile["artwork_id"] for tile in listed["artwork"]] == [str(new_art)]
    assert [row["track_id"] for row in detail["items"]] == [str(t) for t in new_tracks]
    assert detail["item_count"] == 2
