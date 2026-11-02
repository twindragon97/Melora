"""`PostgresGenerationStateStore` contra PostgreSQL real (M23b S12c). Rol del worker; el propietario siembra."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from melora.personalization.generation_state_store import PostgresGenerationStateStore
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


async def test_no_se_reclama_con_not_before_futuro_ni_sin_demanda_ni_con_vinculo_no_linked(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    await candidate(e, not_before=datetime.now(timezone.utc) + timedelta(hours=1))
    await candidate(e, demand="none")
    await candidate(e, status="auth_error")

    assert await store.claim_next() is None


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
        user_id, "awaiting_duration", counts_toward_cycle=False, next_not_before=later,
        demand_after="initial", needs_tag_fill=True,
    )
    row = await state(e, user_id)
    assert (row["cycle_turns"], row["last_outcome"], row["needs_tag_fill"], row["demand"]) == (
        0, "awaiting_duration", True, "initial",
    )
    assert row["not_before"] == later and row["last_turn_at"] is not None

    await store.record_turn(
        user_id, "no_candidates", counts_toward_cycle=True, next_not_before=later,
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
            user_id, "budget_exhausted", counts_toward_cycle=True, next_not_before=None,
            demand_after="filling", needs_tag_fill=False,
        )
    assert (await state(e, user_id))["cycle_turns"] == 3

    await store.record_turn(
        user_id, "published", counts_toward_cycle=True, next_not_before=None,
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


async def test_ensure_state_es_idempotente_y_no_pisa_lo_existente(e: E) -> None:
    store = PostgresGenerationStateStore(e.worker)
    fresh = await new_user(e)
    await store.ensure_state(fresh)
    await store.ensure_state(fresh)
    row = await state(e, fresh)
    assert (row["demand"], row["cycle_turns"], row["needs_tag_fill"]) == ("none", 0, False)

    existing = await candidate(e, demand="filling")
    await store.ensure_state(existing)
    assert (await state(e, existing))["demand"] == "filling"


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


async def test_bootstrap_crea_fila_solo_para_ready_vinculado_sin_fila(e: E) -> None:
    await only_mine(e)
    store = PostgresGenerationStateStore(e.worker)
    ready = (await e.rdy(engine="ready")).user_id
    already = (await e.rdy(engine="ready")).user_id
    await e.x("INSERT INTO mix_generation_state (user_id, demand) VALUES (:u, 'filling')", u=already)
    not_ready = (await e.rdy(engine="insufficient")).user_id
    unlinked = (await e.rdy(engine="ready", status="auth_error")).user_id

    created = await store.bootstrap_missing_states(timedelta(minutes=30))

    assert created == 1
    row = await state(e, ready)
    now = datetime.now(timezone.utc)
    assert row["demand"] == "initial" and now - timedelta(minutes=1) <= row["not_before"] <= now + timedelta(minutes=30)
    assert (await state(e, already))["demand"] == "filling"
    assert await e.q("SELECT 1 FROM mix_generation_state WHERE user_id = :u", u=not_ready) == []
    assert await e.q("SELECT 1 FROM mix_generation_state WHERE user_id = :u", u=unlinked) == []
    assert await store.bootstrap_missing_states() == 0
