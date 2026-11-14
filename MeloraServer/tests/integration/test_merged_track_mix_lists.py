"""M24d S4c-2: las listas de mezclas y recomendaciones que el usuario ve no repiten una pista fusionada.

`mix_item` y `recommendation_item` no se reescriben al fusionar (spec m24d §4.2): una lista guardada puede llevar
la absorbida (A) y la superviviente (B) a la vez. Resolver sin deduplicar mostraría la misma canción dos veces, así
que cada lectura debe resolver a B **y** quedarse con la primera aparición, en la posición de esa primera.

Se fusiona a mano con el rol propietario. Todas las pistas de `e.track` son visibles para estas consultas (no se
filtra por audio) y llevan artistas distintos si se pide.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from melora.media.artwork_refs import ArtworkRefs
from melora.personalization import mix_save
from melora.personalization.mix_reading import get_mix
from melora.personalization.mix_save import MixSaveStatus, save_mix_as_playlist
from melora.personalization.recommendation_reading import read_quick_pick_track_ids
from tests.integration.test_artwork_chain import _BLURHASH, _artwork
from tests.integration.test_generation_snapshot_store import item, load, mix
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)


async def _pool(e: E, count: int) -> list[uuid.UUID]:
    return [await e.track(await e.artist(e.name(f"Band {n}")), f"Song {n}") for n in range(count)]


async def _merge(e: E, absorbed: uuid.UUID, survivor: uuid.UUID) -> None:
    await e.x("UPDATE track SET merged_into_id = :b WHERE id = :a", a=absorbed, b=survivor)


async def _mix_with(e: E, guard, order: list[uuid.UUID]) -> uuid.UUID:
    mix_id = await mix(e, guard.user_id, "discovery", 0, 1)
    for position, track_id in enumerate(order):
        await item(e, mix_id, 1, position, track_id)
    return mix_id


# --- 1. mix_reading._CURRENT_TRACKS --------------------------------------------------------------------


async def test_el_mix_con_a_y_b_sale_con_b_una_vez_en_la_posicion_de_la_primera(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[0], p[1], p[2], p[3]])
    await _merge(e, p[1], p[3])

    async with e.owner.begin() as connection:
        _, tracks = await get_mix(connection, guard.user_id, mix_id)  # type: ignore[misc]

    assert tracks == [p[0], p[3], p[2]]


async def test_el_mix_con_b_antes_que_a_conserva_la_posicion_de_b(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[3], p[0], p[1], p[2]])
    await _merge(e, p[1], p[3])

    async with e.owner.begin() as connection:
        _, tracks = await get_mix(connection, guard.user_id, mix_id)  # type: ignore[misc]

    assert tracks == [p[3], p[0], p[2]]


async def test_sin_fusion_las_cuatro_distintas_salen_en_su_orden(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[2], p[0], p[3], p[1]])

    async with e.owner.begin() as connection:
        _, tracks = await get_mix(connection, guard.user_id, mix_id)  # type: ignore[misc]

    assert tracks == [p[2], p[0], p[3], p[1]]


# --- 1b. mix_reading._PRIMARY_ARTISTS (`artist_names` va en la lista de mixes de la ruta) -----------------


async def test_los_artistas_del_mix_no_cuentan_doble_la_pista_fusionada(e: E) -> None:
    guard = await e.user()
    names = [e.name(f"Artist {n}") for n in range(4)]
    artists = [await e.artist(name) for name in names]
    t0 = await e.track(artists[0], "Zero")
    absorbed = await e.track(artists[1], "One A")
    survivor = await e.track(artists[1], "One B")
    t2 = await e.track(artists[2], "Two")
    t3 = await e.track(artists[3], "Three")
    mix_id = await _mix_with(e, guard, [t0, absorbed, survivor, t2, t3])
    await _merge(e, absorbed, survivor)

    async with e.owner.begin() as connection:
        summary, _ = await get_mix(connection, guard.user_id, mix_id)  # type: ignore[misc]

    # Con el duplicado contado, el artista 1 tendría 2 y saldría primero.
    assert summary.artist_names == (names[0], names[1], names[2])


# --- 2. mix_save._GENERATION_TRACKS --------------------------------------------------------------------


async def _playlist_tracks(e: E, playlist_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await e.q("SELECT track_id FROM playlist_item WHERE playlist_id = :p ORDER BY position", p=playlist_id)
    return [row["track_id"] for row in rows]


async def test_guardar_el_mix_no_deja_el_duplicado_en_la_playlist(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[0], p[1], p[2], p[3]])
    await _merge(e, p[1], p[3])

    async with e.owner.begin() as connection:
        outcome = await save_mix_as_playlist(
            connection, guard.user_id, mix_id, 1, datetime.date.today(), uuid.uuid4()
        )

    assert outcome.status is MixSaveStatus.CREATED and outcome.playlist is not None
    assert await _playlist_tracks(e, outcome.playlist.id) == [p[0], p[3], p[2]]


async def test_guardar_sin_fusion_copia_las_cuatro_en_su_orden(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[2], p[0], p[3], p[1]])

    async with e.owner.begin() as connection:
        outcome = await save_mix_as_playlist(
            connection, guard.user_id, mix_id, 1, datetime.date.today(), uuid.uuid4()
        )

    assert outcome.playlist is not None
    assert await _playlist_tracks(e, outcome.playlist.id) == [p[2], p[0], p[3], p[1]]


# --- 3. recommendation_reading._QUICK_PICK_TRACKS ------------------------------------------------------


async def _quick_picks(e: E, guard, order: list[uuid.UUID]) -> None:
    await e.x(
        "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:u, 'quick_picks', now())",
        u=guard.user_id,
    )
    for position, track_id in enumerate(order):
        await e.x(
            "INSERT INTO recommendation_item (user_id, surface, position, track_id) "
            "VALUES (:u, 'quick_picks', :p, :t)",
            u=guard.user_id,
            p=position,
            t=track_id,
        )


async def test_quick_picks_con_a_y_b_salen_con_b_una_vez_en_la_posicion_de_la_primera(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    await _quick_picks(e, guard, [p[0], p[1], p[2], p[3]])
    await _merge(e, p[1], p[3])

    async with e.owner.begin() as connection:
        tracks = await read_quick_pick_track_ids(connection, guard.user_id)

    assert tracks == [p[0], p[3], p[2]]


async def test_quick_picks_sin_fusion_salen_las_cuatro_en_su_orden(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    await _quick_picks(e, guard, [p[2], p[0], p[3], p[1]])

    async with e.owner.begin() as connection:
        tracks = await read_quick_pick_track_ids(connection, guard.user_id)

    assert tracks == [p[2], p[0], p[3], p[1]]


# --- 4. artwork_refs._SELECT_MIX_TILES_SQL -------------------------------------------------------------


async def _with_artwork(e: E, track_id: uuid.UUID) -> uuid.UUID:
    artwork_id = await _artwork(e.owner, state="pending", blurhash=_BLURHASH)
    await e.x("UPDATE track SET artwork_id = :a WHERE id = :t", a=artwork_id, t=track_id)
    return artwork_id


async def test_el_mosaico_del_mix_resuelve_la_caratula_de_b_y_no_gasta_posicion_en_el_duplicado(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 5)
    art = [await _with_artwork(e, track_id) for track_id in p]
    # [A, B, C, D, E] con A fusionada en B y `scan_limit` 4: con la lista deduplicada antes del tope salen
    # cuatro teselas distintas (B, C, D, E); deduplicando después, o sin deduplicar, se quedan en tres o una.
    mix_id = await _mix_with(e, guard, [p[0], p[1], p[2], p[3], p[4]])
    await _merge(e, p[0], p[1])

    tiles = (await ArtworkRefs(e.owner).resolve_mix_tiles(guard.user_id, [mix_id], 4))[mix_id]

    assert [tile.artwork_id for tile in tiles] == [art[1], art[2], art[3], art[4]]


async def test_el_mosaico_sin_fusion_toma_las_cuatro_primeras(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 5)
    art = [await _with_artwork(e, track_id) for track_id in p]
    mix_id = await _mix_with(e, guard, [p[0], p[1], p[2], p[3], p[4]])

    tiles = (await ArtworkRefs(e.owner).resolve_mix_tiles(guard.user_id, [mix_id], 4))[mix_id]

    assert [tile.artwork_id for tile in tiles] == art[:4]


# --- 5. generation_snapshot_store._SELECT_ENTRY_TRACK --------------------------------------------------


async def _track_radio(e: E, guard, entry: uuid.UUID) -> None:
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin, entry_kind, entry_ref, last_requested_at) "
        "VALUES (:i, :u, 'radio', 0, 1, now(), true, now() + interval '1 day', 'Radio', 'artist', :k, 'Band', "
        "'on_demand', 'track', :ref, now())",
        i=uuid.uuid4(),
        u=guard.user_id,
        k=e.key("Band"),
        ref=entry,
    )


async def test_la_radio_antigua_con_entrada_absorbida_resuelve_a_la_superviviente(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 2)
    await _track_radio(e, guard, p[0])
    await _merge(e, p[0], p[1])

    snapshot = await load(e, guard)

    assert [radio.entry_key for radio in snapshot.on_demand_radios] == [(e.key("Band 1"), "song 1")]


async def test_la_radio_sin_fusion_conserva_su_pista_de_entrada(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 2)
    await _track_radio(e, guard, p[0])

    snapshot = await load(e, guard)

    assert [radio.entry_key for radio in snapshot.on_demand_radios] == [(e.key("Band 0"), "song 0")]


# --- 4. mix_reading._MIX_COLUMNS: `item_count` sale al cliente y debe coincidir con el detalle -----------------


async def test_item_count_del_mix_coincide_con_las_pistas_del_detalle_tras_fusionar(e: E) -> None:
    guard = await e.user()
    p = await _pool(e, 4)
    mix_id = await _mix_with(e, guard, [p[0], p[1], p[2], p[3]])
    await _merge(e, p[1], p[3])

    async with e.owner.begin() as connection:
        summary, tracks = await get_mix(connection, guard.user_id, mix_id)  # type: ignore[misc]

    assert len(tracks) == 3
    assert summary.item_count == len(tracks)


# --- 5. mix_save resuelve el lote una vez, no una consulta por ítem ------------------------------------------


async def _lock_statements_when_saving(e: E, size: int) -> int:
    from sqlalchemy import event

    guard = await e.user()
    p = await _pool(e, size)
    mix_id = await _mix_with(e, guard, p)
    statements: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        if "FOR KEY SHARE" in statement:
            statements.append(statement)

    sync_engine = e.owner.sync_engine
    event.listen(sync_engine, "before_cursor_execute", count)
    try:
        async with e.owner.begin() as connection:
            outcome = await save_mix_as_playlist(
                connection, guard.user_id, mix_id, 1, datetime.date.today(), uuid.uuid4()
            )
    finally:
        event.remove(sync_engine, "before_cursor_execute", count)
    assert outcome.status is MixSaveStatus.CREATED
    return len(statements)


async def test_guardar_un_mix_resuelve_las_pistas_en_una_consulta_sea_cual_sea_su_tamano(e: E) -> None:
    assert await _lock_statements_when_saving(e, 2) == 1
    assert await _lock_statements_when_saving(e, 6) == 1


async def test_el_lote_del_mix_guardado_contiene_la_superviviente_y_no_la_absorbida(
    e: E, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cubre el lote de `mix_save`: con A ya fusionada en B, la playlist guarda B y A no aparece.

    `_GENERATION_TRACKS` ya resuelve la fusion al leer, asi que para que `live_ids[track_id]` sea lo que decide se
    simula la carrera real: la lectura trae los ids **de antes** del merge (que confirma entre la lectura y el
    bloqueo). Si `mix_save` insertara `track_id` en vez de `live_ids[track_id]`, la cuenta de consultas seguiria
    en una y solo esta aserccion lo vería.
    """
    from sqlalchemy import text

    monkeypatch.setattr(
        mix_save,
        "_GENERATION_TRACKS",
        text(
            "SELECT track_id FROM mix_item WHERE mix_id = :mix_id AND generation = :generation ORDER BY position"
        ),
    )
    guard = await e.user()
    p = await _pool(e, 5)
    mix_id = await _mix_with(e, guard, p)
    await _merge(e, p[0], p[4])
    await _merge(e, p[2], p[3])

    async with e.owner.begin() as connection:
        outcome = await save_mix_as_playlist(
            connection, guard.user_id, mix_id, 1, datetime.date.today(), uuid.uuid4()
        )

    assert outcome.status is MixSaveStatus.CREATED and outcome.playlist is not None
    saved = await _playlist_tracks(e, outcome.playlist.id)
    assert p[0] not in saved and p[2] not in saved
    assert set(saved) == {p[1], p[3], p[4]}
