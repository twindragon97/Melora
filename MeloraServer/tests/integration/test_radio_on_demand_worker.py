"""El worker de la radio `on_demand` de punta a punta (M23c I-S11, spec m23c-mixes §4.5) contra PostgreSQL real.

Reutiliza el arnés de `test_generation_turn_e2e` (turno real con el rol del worker, proveedor sin red, presupuesto de
YouTube Music) y el `LISTEN` real de `test_mix_invalidation`. La prioridad de `claim_next` entre radio parcial y sin
construir ya la cubre `test_generation_state_store`; aquí sólo se añade la radio sin construir frente a un usuario
normal. El aviso no lleva `mix_ids` (la carga es `{user_id, scope}` y quien reenvía relee la base).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from melora.personalization.generation_state_store import PostgresGenerationStateStore
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.radio_on_demand import RADIO_ON_DEMAND_GIVE_UP_TURNS, RADIO_ON_DEMAND_MIN_PUBLISH
from melora.lastfm.personalization_notify import PERSONALIZATION_MIXES_CHANNEL
from tests.integration.test_generation_snapshot_store import similar, top_track
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (`_clean` es autouse)
    _BUDGET_TOKENS,
    _DUE_NOW,
    _budget_tokens,
    _clean,
    _Provider,
    _runner,
    _seed_user,
    _state,
)
from tests.integration.test_mix_invalidation import _listening, _of
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

LONG_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)
_SIMILARS = 5
#: Una pista por artista: la radio sembrada queda en 6 (entrada + 5 similares), entre el mínimo de publicación y el
#: objetivo, así que un mínimo mal puesto la dejaría sin publicar.
_TRACKS_PER_ARTIST = 1


async def _graph(e: E, label: str, *, with_catalog: bool = True) -> tuple[str, list[uuid.UUID]]:
    """Un artista con su caché de Last.fm leída (`similar` y `top_tracks` conocidos) y sus pistas en catálogo."""
    key = e.key(label)
    await e.graph(key, similars=0, tags=0)
    await e.x("UPDATE lastfm_artist_cache SET top_tracks_status = 'ok' WHERE artist_key = :k", k=key)
    track_ids: list[uuid.UUID] = []
    if with_catalog:
        artist_id = await e.artist(e.name(label))
        for rank in range(_TRACKS_PER_ARTIST):
            title = f"{label} hit {rank}"
            await top_track(e, key, title, rank + 1)
            track_ids.append(await e.track(artist_id, title))
    return key, track_ids


async def _seed_graph(e: E, *, similars: int) -> tuple[str, str, uuid.UUID]:
    """Semilla con `similars` similares; devuelve (clave, nombre, pista de entrada del propio artista)."""
    seed_key, seed_tracks = await _graph(e, "Rad")
    for index in range(similars):
        other, _ = await _graph(e, f"Sim{index}")
        await similar(e, seed_key, other, 0.9 - index * 0.05)
    return seed_key, e.name("Rad"), seed_tracks[0]


async def _user(e: E, *, demand: str = "filling", with_profile: bool = True):
    guard = await e.rdy(engine="ready")
    if with_profile:
        await e.put_signals(guard, [("top_artist", "overall", e.key("Perfil"), "", 1000)])
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, :d, now() - interval '1 minute') "
        "ON CONFLICT (user_id) DO UPDATE SET demand = :d, not_before = now() - interval '1 minute'",
        u=guard.user_id,
        d=demand,
    )
    return guard


async def _radio(  # noqa: PLR0913
    e: E,
    guard,
    seed_key: str,
    seed_name: str,
    *,
    entry_track: uuid.UUID | None = None,
    requested_ago: timedelta = timedelta(0),
    filling: bool = True,
    due_in: timedelta = timedelta(days=1),
    items: int = 0,
    generated_ago: timedelta = timedelta(0),
) -> uuid.UUID:
    mix_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin, entry_kind, entry_ref, last_requested_at) "
        "VALUES (:i, :u, 'radio', 0, 1, now() - make_interval(secs => :gen), :f, now() + make_interval(secs => :due), "
        "'Radio', 'artist', :k, :n, 'on_demand', :ek, :er, now() - make_interval(secs => :ago))",
        gen=generated_ago.total_seconds(),
        i=mix_id,
        u=guard.user_id,
        f=filling,
        due=due_in.total_seconds(),
        k=seed_key,
        n=seed_name,
        ek="track" if entry_track else "artist",
        er=entry_track,
        ago=requested_ago.total_seconds(),
    )
    artist_id = await e.artist(e.name(f"Viejo {mix_id.hex[:6]}"))
    for position in range(1, items + 1):
        track_id = await e.track(artist_id, f"Item {mix_id.hex[:6]} {position}")
        await e.x(
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, :p, :t)",
            m=mix_id,
            p=position - 1,  # el publicador numera desde 0
            t=track_id,
        )
    return mix_id


async def _radio_row(e: E, mix_id: uuid.UUID) -> dict | None:
    rows = await e.q("SELECT * FROM mix WHERE id = :m", m=mix_id)
    return dict(rows[0]) if rows else None


async def _item_ids(e: E, mix_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await e.q(
        "SELECT i.track_id FROM mix_item i JOIN mix m ON m.id = i.mix_id AND m.current_generation = i.generation "
        "WHERE i.mix_id = :m ORDER BY i.position",
        m=mix_id,
    )
    return [r["track_id"] for r in rows]


async def _turn(e: E, runner: Any, guard) -> bool:
    await e.x(_DUE_NOW, u=guard.user_id)
    return await runner.run_once()


# 1 y 2. Arranque inmediato y aviso ------------------------------------------------------------------


async def test_la_radio_nueva_publica_en_un_turno_desde_lo_materializado_y_sin_reservar_cubeta(e: E) -> None:  # noqa: F811
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e)
    mix_id = await _radio(e, guard, seed_key, seed_name, entry_track=entry)
    provider = _Provider()

    assert await _turn(e, _runner(e, provider), guard) is True

    items = await _item_ids(e, mix_id)
    assert len(items) >= RADIO_ON_DEMAND_MIN_PUBLISH
    assert items[0] == entry
    assert len(set(items)) == len(items)
    assert provider.calls == 0
    assert await _budget_tokens(e) == _BUDGET_TOKENS


async def test_el_turno_de_la_radio_avisa_con_scope_mixes(e: E) -> None:  # noqa: F811
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e)
    mix_id = await _radio(e, guard, seed_key, seed_name, entry_track=entry)
    runner = _runner(e, _Provider())

    async with _listening(e) as received:
        await _turn(e, runner, guard)
        notes = await _of(e, received, guard)

    mixes = [note for channel, note in notes if channel == PERSONALIZATION_MIXES_CHANNEL]
    assert mixes
    assert all(note == {"user_id": str(guard.user_id), "scope": "mixes"} for note in mixes)
    assert await _item_ids(e, mix_id), "el aviso va con la radio ya publicada"


# 3. Prioridad (sólo lo no cubierto) ------------------------------------------------------------------


async def test_la_radio_sin_construir_se_reclama_antes_que_un_usuario_normal(e: E) -> None:  # noqa: F811
    await e.x("DELETE FROM mix_generation_state")
    normal = await _user(e, demand="initial")
    await e.x("UPDATE mix_generation_state SET not_before = :n, last_turn_at = :n WHERE user_id = :u", u=normal.user_id, n=LONG_AGO)
    radio_user = await _user(e, demand="none")
    await e.x("UPDATE mix_generation_state SET last_turn_at = now() WHERE user_id = :u", u=radio_user.user_id)
    await _radio(e, radio_user, e.key("X"), e.name("X"))

    store = PostgresGenerationStateStore(e.worker)

    assert (await store.claim_next()).user_id == radio_user.user_id
    assert (await store.claim_next()).user_id == normal.user_id


# 4. Sin grafo -----------------------------------------------------------------------------------------


async def test_con_el_grafo_conocido_y_vacio_la_radio_se_rinde_con_cero_items_y_avisa(e: E) -> None:  # noqa: F811
    seed_key, _ = await _graph(e, "Vacia", with_catalog=False)
    guard = await _user(e, with_profile=False)
    mix_id = await _radio(e, guard, seed_key, e.name("Vacia"))
    runner = _runner(e, _Provider())

    turns = 0
    async with _listening(e) as received:
        while (await _radio_row(e, mix_id))["is_filling"] and turns <= RADIO_ON_DEMAND_GIVE_UP_TURNS + 1:
            if not await _turn(e, runner, guard):
                break
            turns += 1
        notes = await _of(e, received, guard)

    row = await _radio_row(e, mix_id)
    assert row is not None and row["is_filling"] is False, f"tras {turns} turnos"
    assert await _item_ids(e, mix_id) == []
    assert turns == RADIO_ON_DEMAND_GIVE_UP_TURNS
    assert [n for c, n in notes if c == PERSONALIZATION_MIXES_CHANNEL]


async def test_la_radio_fria_junto_a_un_periodico_que_resuelve_no_se_cierra_antes_de_leer_el_grafo(e: E) -> None:  # noqa: F811
    # R-sG2: el periódico suma turnos al ciclo (`cycle_turns = 3` -> 4 con las resoluciones del turno); la radio de un
    # artista sin grafo leído no puede darse por perdida con 0 pistas mientras Last.fm no lo haya leído.
    guard = await _seed_user(e, demand="filling", seeds_count=2, similars_per_seed=3, tracks_per_artist=4)
    await e.x("UPDATE mix_generation_state SET cycle_turns = 3 WHERE user_id = :u", u=guard.user_id)
    mix_id = await _radio(e, guard, e.key("Fria"), e.name("Fria"))
    runner = _runner(e, _Provider())

    for turn in range(7):  # los periódicos acaban de publicar y llenarse en pocos turnos; el ciclo ya pasa de 4
        await _turn(e, runner, guard)
        row = await _radio_row(e, mix_id)
        assert row is not None and row["is_filling"] is True, f"turno {turn + 1}"
        assert await _item_ids(e, mix_id) == []
        assert (await _state(e, guard))["demand"] != "none", f"turno {turn + 1}"


async def test_la_radio_hecha_con_pistas_bajo_el_objetivo_se_cierra_avisa_y_no_se_reclama(e: E) -> None:  # noqa: F811
    # R-sG1: con 6 pistas y todo decidido, el turno acaba sin demanda y `is_filling` debe bajar; si no, `claim_next`
    # la reclama cada 5 minutos hasta los 30 días de inactividad.
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e)
    mix_id = await _radio(e, guard, seed_key, seed_name, entry_track=entry)
    runner = _runner(e, _Provider())

    turns = 0
    async with _listening(e) as received:
        while turns <= RADIO_ON_DEMAND_GIVE_UP_TURNS + 1:
            if not await _turn(e, runner, guard):
                break
            turns += 1
            if not (await _radio_row(e, mix_id))["is_filling"]:
                break
        notes = await _of(e, received, guard)

    row = await _radio_row(e, mix_id)
    assert row is not None
    assert RADIO_ON_DEMAND_MIN_PUBLISH <= len(await _item_ids(e, mix_id)) < 50
    assert row["is_filling"] is False
    assert [n for c, n in notes if c == PERSONALIZATION_MIXES_CHANNEL]
    await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 hour', last_turn_at = now() - interval '1 hour'")
    assert await PostgresGenerationStateStore(e.worker).claim_next() is None


async def test_close_done_radio_cierra_la_de_una_a_cuatro_pistas_y_no_la_vacia(e: E) -> None:  # noqa: F811
    # R-sG2: la radio corta terminada se cierra; la de 0 pistas es de `close_unbuilt_radio`.
    guard = await _user(e)
    empty = await _radio(e, guard, e.key("Vacia"), e.name("Vacia"))
    few = await _radio(e, guard, e.key("Poca"), e.name("Poca"), items=RADIO_ON_DEMAND_MIN_PUBLISH - 2)
    enough = await _radio(e, guard, e.key("Basta"), e.name("Basta"), items=RADIO_ON_DEMAND_MIN_PUBLISH)
    store = PostgresMixPublisherStore(e.worker)
    from melora.personalization.batch_plan import seeded_ref

    assert await store.close_done_radio(guard, seeded_ref("radio", "on_demand", e.key("Vacia"))) is False
    assert await store.close_done_radio(guard, seeded_ref("radio", "on_demand", e.key("Poca"))) is True
    assert await store.close_done_radio(guard, seeded_ref("radio", "on_demand", e.key("Basta"))) is True
    assert (await _radio_row(e, empty))["is_filling"] is True
    assert (await _radio_row(e, few))["is_filling"] is False
    assert (await _radio_row(e, enough))["is_filling"] is False


async def test_la_radio_hecha_con_tres_pistas_se_cierra_en_el_turno_y_no_se_reclama(e: E) -> None:  # noqa: F811
    # R-sG2: 3 pistas ya publicadas, grafo conocido y todo decidido; el turno acaba sin demanda y la radio no se queda
    # en `is_filling` ni la reclama `claim_next`.
    seed_key, seed_name, _ = await _seed_graph(e, similars=0)
    guard = await _user(e, demand="none")
    mix_id = await _radio(e, guard, seed_key, seed_name, items=3)
    runner = _runner(e, _Provider())

    turns = 0
    while turns <= RADIO_ON_DEMAND_GIVE_UP_TURNS + 1 and (await _radio_row(e, mix_id))["is_filling"]:
        if not await _turn(e, runner, guard):
            break
        turns += 1

    row = await _radio_row(e, mix_id)
    assert row is not None
    assert 3 <= len(await _item_ids(e, mix_id)) < RADIO_ON_DEMAND_MIN_PUBLISH  # el turno añade la top de la semilla
    assert row["is_filling"] is False
    await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 hour', last_turn_at = now() - interval '1 hour'")
    assert await PostgresGenerationStateStore(e.worker).claim_next() is None


# 5. Limpieza ------------------------------------------------------------------------------------------


async def test_la_on_demand_inactiva_30_dias_se_borra_con_sus_items_y_la_reciente_no(e: E) -> None:  # noqa: F811
    guard = await _user(e, with_profile=False)
    old = await _radio(e, guard, e.key("Old"), e.name("Old"), requested_ago=timedelta(days=31), filling=False, items=3)
    recent = await _radio(e, guard, e.key("New"), e.name("New"), requested_ago=timedelta(days=5), filling=False, items=3)
    runner = _runner(e, _Provider())

    await _turn(e, runner, guard)

    assert await _radio_row(e, old) is None
    assert await e.q("SELECT 1 FROM mix_item WHERE mix_id = :m", m=old) == []
    assert await _radio_row(e, recent) is not None
    assert len(await _item_ids(e, recent)) == 3


async def test_remove_idle_radios_no_toca_la_radio_system_ni_la_reciente(e: E) -> None:  # noqa: F811
    guard = await _user(e, demand="none")
    system_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin) VALUES (:i, :u, 'radio', 0, 1, now(), false, "
        "now() - interval '60 days', 'Radio', 'artist', :k, 'Sys', 'system')",
        i=system_id,
        u=guard.user_id,
        k=e.key("Sys"),
    )
    old = await _radio(e, guard, e.key("Old"), e.name("Old"), requested_ago=timedelta(days=31), filling=False)
    store = PostgresMixPublisherStore(e.worker)

    removed = await store.remove_idle_radios(guard, timedelta(days=30))

    assert removed == (old,)
    assert await _radio_row(e, system_id) is not None


# 6. remove_departed_seeded ---------------------------------------------------------------------------


async def test_remove_departed_seeded_borra_el_system_vencido_pero_no_la_on_demand(e: E) -> None:  # noqa: F811
    guard = await _user(e, demand="none")
    system_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin) VALUES (:i, :u, 'radio', 0, 1, now(), false, "
        "now() - interval '1 day', 'Radio', 'artist', :k, 'Sys', 'system')",
        i=system_id,
        u=guard.user_id,
        k=e.key("Sys"),
    )
    on_demand = await _radio(
        e, guard, e.key("Pedida"), e.name("Pedida"), filling=False, due_in=timedelta(days=-1), items=2
    )
    store = PostgresMixPublisherStore(e.worker)

    removed = await store.remove_departed_seeded(guard, [])

    assert removed == (system_id,)
    assert await _radio_row(e, on_demand) is not None
    assert len(await _item_ids(e, on_demand)) == 2


# 6b. Regenerar al pedirla (R-sA4/R-sA5/R-sG5) -----------------------------------------------------------


async def test_la_on_demand_vencida_y_pedida_se_regenera_aunque_el_usuario_este_en_initial(e: E) -> None:  # noqa: F811
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e, demand="initial")
    mix_id = await _radio(
        e, guard, seed_key, seed_name, entry_track=entry, filling=False, due_in=timedelta(days=-1),
        requested_ago=timedelta(hours=1), generated_ago=timedelta(days=2), items=3,
    )

    assert await _turn(e, _runner(e, _Provider()), guard) is True

    row = await _radio_row(e, mix_id)
    assert row["current_generation"] == 2
    assert len(await _item_ids(e, mix_id)) >= RADIO_ON_DEMAND_MIN_PUBLISH


async def test_la_on_demand_cerrada_sin_material_y_pedida_dentro_de_24h_se_regenera(e: E) -> None:  # noqa: F811
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e, demand="regeneration")
    mix_id = await _radio(
        e, guard, seed_key, seed_name, entry_track=entry, filling=False, due_in=timedelta(hours=22),
        requested_ago=timedelta(hours=1), generated_ago=timedelta(hours=2), items=0,
    )

    assert await _turn(e, _runner(e, _Provider()), guard) is True

    row = await _radio_row(e, mix_id)
    assert row["current_generation"] == 2
    assert len(await _item_ids(e, mix_id)) >= RADIO_ON_DEMAND_MIN_PUBLISH


async def test_la_on_demand_vencida_pero_no_pedida_de_nuevo_no_se_regenera(e: E) -> None:  # noqa: F811
    seed_key, seed_name, entry = await _seed_graph(e, similars=_SIMILARS)
    guard = await _user(e, demand="initial")
    mix_id = await _radio(
        e, guard, seed_key, seed_name, entry_track=entry, filling=False, due_in=timedelta(days=-1),
        requested_ago=timedelta(days=3), generated_ago=timedelta(days=2), items=3,
    )

    await _turn(e, _runner(e, _Provider()), guard)

    assert (await _radio_row(e, mix_id))["current_generation"] == 1


# 7. Sin regeneración propia --------------------------------------------------------------------------


async def test_la_on_demand_vencida_no_promueve_a_regeneracion_pero_la_system_si(e: E) -> None:  # noqa: F811
    store = PostgresGenerationStateStore(e.worker)
    only_radio = await _user(e, demand="none")
    await _radio(
        e, only_radio, e.key("Pedida"), e.name("Pedida"), requested_ago=timedelta(days=2), filling=False,
        due_in=timedelta(days=-1), items=2,
    )
    with_system = await _user(e, demand="none")
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:i, :u, 'daily', 1, 1, now(), false, now() - interval '1 day')",
        i=uuid.uuid4(),
        u=with_system.user_id,
    )

    await store.promote_due_regenerations()

    demand = {
        r["user_id"]: r["demand"]
        for r in await e.q(
            "SELECT user_id, demand FROM mix_generation_state WHERE user_id = ANY(:u)",
            u=[only_radio.user_id, with_system.user_id],
        )
    }
    assert demand[only_radio.user_id] == "none"
    assert demand[with_system.user_id] == "regeneration"
