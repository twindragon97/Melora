"""`PostgresGenerationStateStore` contra PostgreSQL real. Rol del worker; el propietario siembra."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from melora.personalization.generation_state_store import PostgresGenerationStateStore, TurnGuard
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.turn_logic import MIX_RETRY_AFTER
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

LONG_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)
RECENT = datetime(2021, 1, 1, tzinfo=timezone.utc)


async def only_mine(e: E) -> None:
    """La base es compartida: ningún estado ajeno puede colarse en el orden de `claim_next`."""
    await e.x("DELETE FROM mix_generation_state")


async def new_user(e: E, *, status: str = "linked") -> uuid.UUID:
    return (await e.user(status=status)).user_id


async def candidate(
    e: E,
    *,
    demand: str = "initial",
    not_before: datetime | None = LONG_AGO,
    last_turn_at: datetime | None = None,
    status: str = "linked",
    with_mix: bool = False,
    mix_due_in: timedelta = timedelta(days=1),
) -> uuid.UUID:
    user_id = await new_user(e, status=status)
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before, last_turn_at) VALUES (:u, :d, :n, :l)",
        u=user_id,
        d=demand,
        n=not_before,
        l=last_turn_at,
    )
    if with_mix:
        await e.x(
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
            "VALUES (:i, :u, 'daily', 1, 1, now(), false, now() + make_interval(secs => :s))",
            i=uuid.uuid4(),
            u=user_id,
            s=mix_due_in.total_seconds(),
        )
    return user_id


async def state(e: E, user_id: uuid.UUID) -> dict:
    return (await e.q("SELECT * FROM mix_generation_state WHERE user_id = :u", u=user_id))[0]


async def test_el_orden_es_sin_mix_primero_y_a_igualdad_el_turno_mas_antiguo_con_null_antes(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    with_mix_old = await candidate(e, with_mix=True, last_turn_at=LONG_AGO)
    no_mix_recent = await candidate(e, last_turn_at=RECENT)
    no_mix_old = await candidate(e, last_turn_at=LONG_AGO)
    no_mix_never = await candidate(e, last_turn_at=None)

    claimed = [(await store.claim_next()).user_id for _ in range(4)]

    assert claimed == [no_mix_never, no_mix_old, no_mix_recent, with_mix_old]
    assert await store.claim_next() is None


async def test_el_reclamo_devuelve_la_username_key_y_aparta_al_usuario(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    user_id = await candidate(e)
    key = (await e.q("SELECT lastfm_username_key FROM lastfm_link WHERE user_id = :u", u=user_id))[0][
        "lastfm_username_key"
    ]

    turn = await store.claim_next()

    assert (turn.user_id, turn.username_key) == (user_id, key)
    assert (await state(e, user_id))["not_before"] > datetime.now(timezone.utc)
    assert await store.claim_next() is None


async def test_no_se_reclama_con_not_before_futuro_ni_sin_demanda(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    await candidate(e, not_before=datetime.now(timezone.utc) + timedelta(hours=1))
    await candidate(e, demand="none")

    assert await store.claim_next() is None


async def test_se_reclama_con_vinculo_no_linked_o_sin_vinculo_y_la_clave_es_none(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    broken = await candidate(e, status="auth_error")
    without_link = await candidate(e)
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=without_link)

    claimed = {turn.user_id: turn.username_key for turn in [await store.claim_next(), await store.claim_next()]}

    assert claimed == {broken: None, without_link: None}
    assert await store.claim_next() is None


async def seed_radio(e: E, user_id: uuid.UUID, items: int, *, filling: bool) -> None:
    mix_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
        "title, seed_kind, seed_key, seed_name, origin, entry_kind, last_requested_at) "
        "VALUES (:i, :u, 'radio', 0, 1, now(), :f, now() + interval '1 day', 'Radio', 'artist', :k, 'Band', "
        "'on_demand', 'artist', now())",
        i=mix_id,
        u=user_id,
        f=filling,
        k=e.key("radio"),
    )
    artist = await e.artist(e.name("Band"))
    for position in range(1, items + 1):
        track_id = await e.track(artist, f"Song {position}")
        await e.x(
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, :p, :t)",
            m=mix_id,
            p=position,
            t=track_id,
        )


async def test_una_radio_parcial_en_llenado_se_reclama_con_demanda_none_y_sin_llenado_no(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    partial = await candidate(e, demand="none")
    await seed_radio(e, partial, 3, filling=True)
    closed = await candidate(e, demand="none")
    await seed_radio(e, closed, 3, filling=False)

    claimed = await store.claim_next()

    assert claimed.user_id == partial
    assert await store.claim_next() is None


async def seed_filling_daily(e: E, user_id: uuid.UUID) -> None:
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, origin) "
        "VALUES (:i, :u, 'daily', 1, 1, now(), true, now() + interval '1 day', 'system')",
        i=uuid.uuid4(),
        u=user_id,
    )


async def test_has_filling_radio_con_el_rol_worker_solo_cuenta_radios_on_demand_en_llenado_del_propio_usuario(
    e: E,
) -> None:
    store = PostgresGenerationStateStore(e.worker)
    filling = await new_user(e)
    await seed_radio(e, filling, 1, filling=True)
    closed = await new_user(e)
    await seed_radio(e, closed, 1, filling=False)
    system_only = await new_user(e)
    await seed_filling_daily(e, system_only)
    bystander = await new_user(e)  # la radio en llenado es de otro usuario

    assert await store.has_filling_radio(filling) is True
    assert await store.has_filling_radio(closed) is False
    assert await store.has_filling_radio(system_only) is False
    assert await store.has_filling_radio(bystander) is False


async def test_la_radio_sin_construir_va_antes_que_la_parcial(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    partial = await candidate(e, demand="none", last_turn_at=LONG_AGO)
    await seed_radio(e, partial, 3, filling=True)
    unbuilt = await candidate(e, demand="none", last_turn_at=RECENT)
    await seed_radio(e, unbuilt, 0, filling=True)

    assert [(await store.claim_next()).user_id for _ in range(2)] == [unbuilt, partial]


async def test_un_usuario_bloqueado_por_otro_worker_se_salta_y_no_se_espera(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    first = await candidate(e, last_turn_at=None)
    second = await candidate(e, last_turn_at=LONG_AGO)

    async with e.owner.begin() as holder:  # otro worker tiene a medias el turno del primero
        await holder.execute(
            text("SELECT 1 FROM mix_generation_state WHERE user_id = :u FOR UPDATE"), {"u": first}
        )
        turn = await asyncio.wait_for(store.claim_next(), timeout=10)

    assert turn.user_id == second


async def test_dos_reclamos_simultaneos_no_dan_el_mismo_usuario(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    users = {await candidate(e) for _ in range(2)}

    turns = await asyncio.gather(store.claim_next(), store.claim_next())

    assert {turn.user_id for turn in turns} == users


async def test_awaiting_duration_no_suma_al_ciclo_y_los_demas_resultados_si(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    user_id = await candidate(e)
    later = datetime.now(timezone.utc) + timedelta(minutes=5)

    await store.record_turn(
        TurnGuard(user_id, 0), "awaiting_duration", counts_toward_cycle=False, next_not_before=later,
        demand_after="initial", needs_tag_fill=True,
    )
    row = await state(e, user_id)
    assert (row["cycle_turns"], row["last_outcome"], row["needs_tag_fill"], row["demand"]) == (
        0, "awaiting_duration", True, "initial",
    )
    assert row["not_before"] == later and row["last_turn_at"] is not None

    await store.record_turn(
        TurnGuard(user_id, 0), "no_candidates", counts_toward_cycle=True, next_not_before=later,
        demand_after="filling", needs_tag_fill=False,
    )
    row = await state(e, user_id)
    assert (row["cycle_turns"], row["demand"], row["needs_tag_fill"]) == (1, "filling", False)


async def test_demanda_none_pone_el_contador_a_cero(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    user_id = await candidate(e)
    for _ in range(3):
        await store.record_turn(
            TurnGuard(user_id, 0), "budget_exhausted", counts_toward_cycle=True, next_not_before=None,
            demand_after="filling", needs_tag_fill=False,
        )
    assert (await state(e, user_id))["cycle_turns"] == 3

    await store.record_turn(
        TurnGuard(user_id, 0), "published", counts_toward_cycle=True, next_not_before=None,
        demand_after="none", needs_tag_fill=False,
    )

    row = await state(e, user_id)
    assert (row["cycle_turns"], row["demand"], row["last_outcome"]) == (0, "none", "published")


async def test_promote_due_regenerations_solo_promueve_con_mix_vencido_y_demanda_none(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    due = await candidate(e, demand="none", with_mix=True, mix_due_in=-timedelta(hours=1))
    not_due = await candidate(e, demand="none", with_mix=True, mix_due_in=timedelta(hours=1))
    no_mix = await candidate(e, demand="none")
    busy = await candidate(e, demand="filling", with_mix=True, mix_due_in=-timedelta(hours=1))

    assert await store.promote_due_regenerations() == 1

    assert (await state(e, due))["demand"] == "regeneration"
    assert (await state(e, not_due))["demand"] == "none"
    assert (await state(e, no_mix))["demand"] == "none"
    assert (await state(e, busy))["demand"] == "filling"
    assert await store.promote_due_regenerations() == 0


async def test_request_initial_crea_con_jitter_acotado_y_no_pisa_una_demanda_en_curso(e: E) -> None:
    store = PostgresGenerationStateStore(e.worker)
    fresh = await new_user(e)
    window = timedelta(minutes=30)

    await store.request_initial(fresh, window)

    row = await state(e, fresh)
    now = datetime.now(timezone.utc)
    assert row["demand"] == "initial" and now - timedelta(minutes=1) <= row["not_before"] <= now + window

    busy = await candidate(e, demand="filling")
    await store.request_initial(busy, window)
    assert (await state(e, busy))["demand"] == "filling"

    idle = await candidate(e, demand="none", not_before=None)
    await store.request_initial(idle, timedelta(0))
    assert (await state(e, idle))["demand"] == "initial"


async def test_bootstrap_crea_fila_para_todo_ready_sin_fila_con_o_sin_vinculo(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    ready = (await e.rdy(engine="ready")).user_id
    already = (await e.rdy(engine="ready")).user_id
    await e.x("INSERT INTO mix_generation_state (user_id, demand) VALUES (:u, 'filling')", u=already)
    not_ready = (await e.rdy(engine="insufficient")).user_id
    unlinked = (await e.rdy(engine="ready", status="auth_error")).user_id

    created = await store.bootstrap_missing_states(timedelta(minutes=30))

    assert created == 2
    now = datetime.now(timezone.utc)
    for user_id in (ready, unlinked):
        row = await state(e, user_id)
        assert row["demand"] == "initial"
        assert now - timedelta(minutes=1) <= row["not_before"] <= now + timedelta(minutes=30)
    assert (await state(e, already))["demand"] == "filling"
    assert await e.q("SELECT 1 FROM mix_generation_state WHERE user_id = :u", u=not_ready) == []
    assert await store.bootstrap_missing_states() == 0


async def test_reset_cycle_reinicia_el_contador_con_la_demanda_viva(e: E) -> None:
    """El reintento tras `MIX_RETRY_AFTER` empieza un ciclo nuevo, no con un solo turno de relleno."""
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    user_id = await candidate(e, demand="regeneration")
    for _ in range(6):
        await store.record_turn(
            TurnGuard(user_id, 0), "no_candidates", counts_toward_cycle=True, next_not_before=None,
            demand_after="regeneration", needs_tag_fill=True,
        )
    assert (await state(e, user_id))["cycle_turns"] == 6

    await store.record_turn(
        TurnGuard(user_id, 0), "no_candidates", counts_toward_cycle=True, next_not_before=None,
        demand_after="regeneration", needs_tag_fill=False, reset_cycle=True,
    )

    row = await state(e, user_id)
    assert (row["cycle_turns"], row["demand"]) == (0, "regeneration")


async def test_regeneracion_agotada_aplazada_no_se_vuelve_a_promover(e: E) -> None:
    """Un mix vencido que no llegó a 12 se aplaza `MIX_RETRY_AFTER`; sin ello se promueve en bucle."""
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    publisher = PostgresMixPublisherStore(e.worker)
    guard = await e.user()
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, 'none', :n)",
        u=guard.user_id, n=LONG_AGO,
    )
    for slot, hours in ((1, -1), (2, 5)):
        await e.x(
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
            "VALUES (:i, :u, 'daily', :s, 1, now(), false, now() + make_interval(hours => :h))",
            i=uuid.uuid4(), u=guard.user_id, s=slot, h=hours,
        )
    assert await store.promote_due_regenerations() == 1
    await e.x("UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=guard.user_id)

    assert await publisher.defer_overdue_regenerations(guard, MIX_RETRY_AFTER) == 1

    assert await store.promote_due_regenerations() == 0
    due = await e.q("SELECT slot, next_due_at - now() AS left FROM mix WHERE user_id = :u ORDER BY slot", u=guard.user_id)
    assert timedelta(hours=23) < due[0]["left"] <= MIX_RETRY_AFTER  # el vencido
    assert timedelta(hours=4) < due[1]["left"] < timedelta(hours=6)  # el que no lo estaba, intacto
    stale = TurnGuard(guard.user_id, guard.purge_epoch + 1)
    assert await publisher.defer_overdue_regenerations(stale, timedelta(days=9)) == 0


async def test_bootstrap_con_el_usuario_borrandose_no_deja_fila_huerfana(e: E) -> None:
    """El barrido que corre mientras se borra la cuenta no puede dejar una fila de estado sin usuario."""
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    ready = (await e.rdy(engine="ready")).user_id

    async with e.owner.connect() as deletion:
        await deletion.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": ready})
        sweeping = asyncio.create_task(store.bootstrap_missing_states(timedelta(minutes=30)))
        await asyncio.sleep(1)
        await deletion.commit()

    # El barrido lee la fila de readiness antes del borrado y la clave foránea del `INSERT` espera al commit: al
    # confirmarse, rechaza la fila y todo el barrido se deshace (el siguiente pasa de largo a ese usuario).
    with pytest.raises(IntegrityError, match="mix_generation_state_user_id_fkey|foreign key"):
        await asyncio.wait_for(sweeping, 10)
    assert await e.q("SELECT 1 FROM mix_generation_state WHERE user_id = :u", u=ready) == []
    assert await e.q("SELECT 1 FROM app_user WHERE id = :u", u=ready) == []
