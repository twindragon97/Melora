"""`public.melora_claim_jobs` (M15 S2-IT1, migracion 0037) contra `melora_ci`.

Lo que solo se ve ejecutando (`docs/specifications/m15-queue.md` §5 S2-IT1, ADR-0028
§2.3, §3.3 y §3.4):

1. la fila centinela (`job_id` nulo) con pausa del admin, freno o ritmo, y que no
   reclama nada;
2. el cobro a la instantanea de solicitantes `active` (los `paused` no pagan, la
   reserva admin no cobra) y el `job_attempt` de la misma transaccion;
3. un job sin solicitantes `active` no se reclama; un usuario sin fila
   `user_scheduler_state` da `MLR09`;
4. tope por usuario, relajacion del tope, envejecidas (con tope: X3) y `E_users`
   (una cabeza bloqueada por otra transaccion salta al usuario entero);
5. anclaje perezoso a `min V` de los activos.

`MLR01` no tiene prueba directa: es una carrera entre la seleccion y el bloqueo que
desde fuera no se puede provocar; lo observable (un job sin `active` no se reclama)
si se prueba en 3.

Cada prueba fija los ajustes de `acquisition_scheduler` y los restaura al terminar. Los
usuarios, pistas y jobs son propios y se borran al final; la base de pruebas no debe
tener otros jobs en cola mientras corre (la funcion mira todos).
"""

from __future__ import annotations

import datetime as dt
import itertools
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_migrations import (
    _INSERT_USER_SQL,
    _seed_user_artist_track_album,
)

_WORKER_ID = "claim-it-worker"
_BASE_SETTINGS = {
    "max_parallel_jobs": 4,
    "per_user_slot_share": 0.5,  # tope por usuario = floor(4 * 0.5) = 2
    "start_interval_ms": 0,
    "start_jitter": 0,
    "admin_priority_max_share": 0.5,  # reserva admin = min(2, cap - 1) = 2
    "max_queue_wait_s": 3600,
    "claim_scan_limit": 16,
}
_RESET_STATE_SQL = (
    "UPDATE acquisition_scheduler SET next_start_not_before = NULL, brake_level = 0, "
    "brake_until = NULL, brake_reason = NULL, clean_since_brake = 0, last_signal_at = NULL, "
    "brake_signal_jobs = '{}', unavailable_streak_jobs = '{}', admin_paused_at = NULL, "
    "admin_paused_by = NULL WHERE id = 1"
)
_CLAIM_SQL = (
    "SELECT job_id, track_id, variant_key, attempts, attempt_no, retry_after_ms "
    "FROM public.melora_claim_jobs(:w, :m, interval '5 minutes')"
)
_REQUESTS_START = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
_request_ticks = itertools.count()


async def _owner_run(settings: Settings, statement: str, params: dict | None = None) -> list:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def _set_scheduler(settings: Settings, **columns: object) -> None:
    """Nombres de columna fijos de la prueba (nunca entrada externa)."""
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    await _owner_run(settings, f"UPDATE acquisition_scheduler SET {assignments} WHERE id = 1", columns)


@pytest.fixture(autouse=True)
async def _scheduler(test_db_env: Settings) -> AsyncIterator[None]:
    await apply_migrations()
    original = (
        await _owner_run(
            test_db_env,
            "SELECT " + ", ".join(_BASE_SETTINGS) + " FROM acquisition_scheduler WHERE id = 1",
        )
    )[0]
    await _owner_run(test_db_env, _RESET_STATE_SQL)
    await _set_scheduler(test_db_env, **_BASE_SETTINGS)
    try:
        yield
    finally:
        await _owner_run(test_db_env, _RESET_STATE_SQL)
        await _set_scheduler(test_db_env, **dict(zip(_BASE_SETTINGS, original, strict=True)))


class _World:
    def __init__(self, user_ids: list[uuid.UUID], artist_id, track_id, album_id) -> None:
        self.user_ids = user_ids
        self.artist_id = artist_id
        self.track_id = track_id
        self.album_id = album_id
        self.job_ids: list[uuid.UUID] = []


@pytest.fixture
async def seed_world(test_db_env: Settings) -> AsyncIterator[Callable[..., Awaitable[_World]]]:
    """Fabrica de mundos (usuarios con su fila de planificador, una pista) y limpieza."""
    worlds: list[_World] = []

    async def build(
        users: list[tuple[float, bool]], *, with_state_rows: bool = True
    ) -> _World:
        engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                first, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                    connection, "tclaim"
                )
                user_ids = [first]
                for _ in users[1:]:
                    extra = uuid.uuid4()
                    await connection.execute(
                        text(_INSERT_USER_SQL), {"id": extra, "n": f"clm{extra.hex[:10]}"}
                    )
                    user_ids.append(extra)
                # Una fila que ya existiese (disparador o ayudante) se sustituye.
                await connection.execute(
                    text("DELETE FROM user_scheduler_state WHERE user_id = ANY (:u)"),
                    {"u": user_ids},
                )
                if with_state_rows:
                    for user_id, (virtual_time, was_active) in zip(user_ids, users, strict=True):
                        await connection.execute(
                            text(
                                "INSERT INTO user_scheduler_state (user_id, virtual_time, was_active) "
                                "VALUES (:u, :v, :w)"
                            ),
                            {"u": user_id, "v": virtual_time, "w": was_active},
                        )
        finally:
            await engine.dispose()
        world = _World(user_ids, artist_id, track_id, album_id)
        worlds.append(world)
        return world

    yield build

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for world in worlds:
                await connection.execute(
                    text("DELETE FROM acquisition_job WHERE id = ANY (:j)"), {"j": world.job_ids}
                )
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = ANY (:u)"), {"u": world.user_ids}
                )
                await connection.execute(
                    text("DELETE FROM album WHERE id = :a"), {"a": world.album_id}
                )
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": world.artist_id}
                )
                await connection.execute(
                    text("DELETE FROM artist WHERE id = :a"), {"a": world.artist_id}
                )
    finally:
        await engine.dispose()


async def _add_job(
    settings: Settings,
    world: _World,
    requesters: dict[int, str],
    *,
    state: str = "queued",
    admin_priority: int | None = None,
    aged: bool = False,
    attempts: int = 0,
    previous_attempts: int = 0,
) -> uuid.UUID:
    """`requesters`: indice de usuario -> estado de su solicitud. Los jobs en curso
    llevan fase y lease, como los dejaria una reclamacion."""
    job_id = uuid.uuid4()
    in_flight = state in ("downloading", "validating")
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, phase, "
                    "locked_by, lease_expires_at, admin_priority, attempts, first_eligible_at) "
                    "VALUES (:j, :t, :v, :s, :p, :l, :e, :a, :n, "
                    "now() - make_interval(secs => :age))"
                ),
                {
                    "j": job_id, "t": world.track_id, "v": f"v-{job_id.hex[:12]}", "s": state,
                    "p": "fetching" if in_flight else None,
                    "l": "other-worker" if in_flight else None,
                    "e": dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1) if in_flight else None,
                    "a": admin_priority, "n": attempts, "age": 7200 if aged else 0,
                },
            )  # fmt: skip
            for index, requester_state in requesters.items():
                await connection.execute(
                    text(
                        "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
                        "VALUES (:i, :j, :u, 'explicit_download', :s, :r)"
                    ),
                    {
                        "i": uuid.uuid4(), "j": job_id, "u": world.user_ids[index],
                        "s": requester_state,
                        "r": _REQUESTS_START + dt.timedelta(seconds=next(_request_ticks)),
                    },
                )  # fmt: skip
            for attempt_no in range(1, previous_attempts + 1):
                await connection.execute(
                    text(
                        "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id) "
                        "VALUES (:i, :j, :n, 'earlier-worker')"
                    ),
                    {"i": uuid.uuid4(), "j": job_id, "n": attempt_no},
                )
    finally:
        await engine.dispose()
    world.job_ids.append(job_id)
    return job_id


async def _claim(settings: Settings, max_jobs: int = 1) -> list:
    """Llama a la funcion como `melora_worker`, el rol que la tiene concedida."""
    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(_CLAIM_SQL), {"w": _WORKER_ID, "m": max_jobs})
            return list(result.all())
    finally:
        await engine.dispose()


async def _scheduler_row(settings: Settings, user_id: uuid.UUID) -> tuple:
    rows = await _owner_run(
        settings,
        "SELECT virtual_time, claims_charged, was_active FROM user_scheduler_state "
        "WHERE user_id = :u",
        {"u": user_id},
    )
    return tuple(rows[0])


async def _job_state(settings: Settings, job_id: uuid.UUID) -> str:
    return (await _owner_run(settings, "SELECT state FROM acquisition_job WHERE id = :j", {"j": job_id}))[
        0
    ][0]


async def _attempt_numbers(settings: Settings, job_id: uuid.UUID) -> list[int]:
    rows = await _owner_run(
        settings,
        "SELECT attempt_no FROM job_attempt WHERE job_id = :j ORDER BY attempt_no",
        {"j": job_id},
    )
    return [row[0] for row in rows]


def _claimed_job_ids(rows: list) -> list[uuid.UUID]:
    return [row.job_id for row in rows if row.job_id is not None]


# --- 1. Centinela: pausa del admin, freno y ritmo ---------------------------------


@pytest.mark.parametrize("cause", ["admin_pause", "brake", "rhythm"])
async def test_con_pausa_freno_o_ritmo_devuelve_el_centinela_y_no_reclama_nada(
    test_db_env: Settings, seed_world, cause: str
) -> None:
    world = await seed_world([(0.0, True)])
    job_id = await _add_job(test_db_env, world, {0: "active"})
    if cause == "admin_pause":
        await _set_scheduler(test_db_env, admin_paused_at=dt.datetime.now(dt.timezone.utc))
    elif cause == "brake":
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_scheduler SET brake_level = 1, brake_reason = 'rate_limited', "
            "last_signal_at = now(), brake_until = now() + interval '30 seconds' WHERE id = 1",
        )
    else:
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_scheduler SET next_start_not_before = now() + interval '10 seconds' "
            "WHERE id = 1",
        )

    rows = await _claim(test_db_env, max_jobs=3)

    assert len(rows) == 1
    sentinel = rows[0]
    assert (sentinel.job_id, sentinel.track_id, sentinel.variant_key) == (None, None, None)
    assert (sentinel.attempts, sentinel.attempt_no) == (None, None)
    if cause == "admin_pause":
        assert sentinel.retry_after_ms is None
    elif cause == "brake":
        assert 25_000 < sentinel.retry_after_ms <= 30_000
    else:
        assert 5_000 < sentinel.retry_after_ms <= 10_000
    assert await _job_state(test_db_env, job_id) == "queued"
    assert await _attempt_numbers(test_db_env, job_id) == []
    assert await _scheduler_row(test_db_env, world.user_ids[0]) == (0.0, 0, True)


async def test_el_ritmo_sortea_el_siguiente_arranque_y_la_segunda_llamada_espera(
    test_db_env: Settings, seed_world
) -> None:
    await _set_scheduler(test_db_env, start_interval_ms=20_000, start_jitter=0)
    world = await seed_world([(0.0, True), (0.0, True)])
    first = await _add_job(test_db_env, world, {0: "active"})
    second = await _add_job(test_db_env, world, {1: "active"})

    rows = await _claim(test_db_env, max_jobs=2)

    # Hay hueco para dos, pero el ritmo deja arrancar uno: una fila de reclamacion,
    # sin centinela mezclado.
    assert len(rows) == 1
    assert rows[0].job_id in (first, second)
    assert rows[0].retry_after_ms is None
    stored = (await _owner_run(
        test_db_env,
        "SELECT extract(epoch FROM next_start_not_before - now()) FROM acquisition_scheduler "
        "WHERE id = 1",
    ))[0][0]  # fmt: skip
    assert 18 < float(stored) <= 20

    waiting = await _claim(test_db_env, max_jobs=2)
    assert len(waiting) == 1
    assert waiting[0].job_id is None
    assert 15_000 < waiting[0].retry_after_ms <= 20_000
    remaining = second if rows[0].job_id == first else first
    assert await _job_state(test_db_env, remaining) == "queued"


# --- 2. Cobro e instantanea ---------------------------------------------------------


async def test_reclamar_cobra_a_todos_los_solicitantes_active_y_no_al_paused(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(3.0, True), (7.0, True), (2.0, True)])
    job_id = await _add_job(
        test_db_env, world, {0: "active", 1: "active", 2: "paused"}
    )

    rows = await _claim(test_db_env)

    assert _claimed_job_ids(rows) == [job_id]
    assert (rows[0].attempts, rows[0].attempt_no, rows[0].retry_after_ms) == (0, 1, None)
    assert rows[0].track_id == world.track_id
    assert await _job_state(test_db_env, job_id) == "downloading"
    locked_by = (await _owner_run(
        test_db_env, "SELECT locked_by FROM acquisition_job WHERE id = :j", {"j": job_id}
    ))[0][0]  # fmt: skip
    assert locked_by == _WORKER_ID
    assert (await _scheduler_row(test_db_env, world.user_ids[0]))[:2] == (4.0, 1)
    assert (await _scheduler_row(test_db_env, world.user_ids[1]))[:2] == (8.0, 1)
    assert (await _scheduler_row(test_db_env, world.user_ids[2]))[:2] == (2.0, 0)
    assert await _attempt_numbers(test_db_env, job_id) == [1]


async def test_el_intento_se_numera_a_continuacion_de_los_anteriores(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    job_id = await _add_job(test_db_env, world, {0: "active"}, attempts=2, previous_attempts=2)

    rows = await _claim(test_db_env)

    assert _claimed_job_ids(rows) == [job_id]
    assert (rows[0].attempts, rows[0].attempt_no) == (2, 3)
    assert await _attempt_numbers(test_db_env, job_id) == [1, 2, 3]


async def test_un_job_de_la_reserva_admin_no_cobra_a_nadie(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(5.0, True), (0.0, True)])
    admin_job = await _add_job(test_db_env, world, {0: "active"}, admin_priority=10)
    normal_job = await _add_job(test_db_env, world, {1: "active"})

    first = await _claim(test_db_env)

    # B tiene el V mas bajo, pero la reserva va antes y no cobra a A.
    assert _claimed_job_ids(first) == [admin_job]
    assert await _scheduler_row(test_db_env, world.user_ids[0]) == (5.0, 0, True)
    assert await _scheduler_row(test_db_env, world.user_ids[1]) == (0.0, 0, True)
    assert await _attempt_numbers(test_db_env, admin_job) == [1]

    second = await _claim(test_db_env)

    assert _claimed_job_ids(second) == [normal_job]
    assert (await _scheduler_row(test_db_env, world.user_ids[1]))[:2] == (1.0, 1)


# --- 3. Sin solicitantes active y MLR09 ----------------------------------------------


async def test_un_job_sin_solicitantes_active_no_se_reclama(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (1.0, True)])
    only_paused = await _add_job(test_db_env, world, {0: "paused"})
    nobody = await _add_job(test_db_env, world, {})
    valid = await _add_job(test_db_env, world, {1: "active"})

    rows = await _claim(test_db_env, max_jobs=3)

    assert _claimed_job_ids(rows) == [valid]
    assert await _job_state(test_db_env, only_paused) == "queued"
    assert await _job_state(test_db_env, nobody) == "queued"
    assert await _attempt_numbers(test_db_env, only_paused) == []
    assert (await _scheduler_row(test_db_env, world.user_ids[0]))[:2] == (0.0, 0)


async def test_un_usuario_sin_fila_de_planificador_da_mlr09_y_no_deja_rastro(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)], with_state_rows=False)
    job_id = await _add_job(test_db_env, world, {0: "active"})

    with pytest.raises(DBAPIError) as raised:
        await _claim(test_db_env)

    original = raised.value.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(
        getattr(original, "__cause__", None), "sqlstate", None
    )
    assert sqlstate == "MLR09"
    assert "scheduler state missing" in str(raised.value)
    assert await _job_state(test_db_env, job_id) == "queued"
    assert await _attempt_numbers(test_db_env, job_id) == []


# --- 4. Tope por usuario, envejecidas y E_users -------------------------------------


async def test_un_usuario_en_su_tope_no_recibe_otro_mientras_otro_tenga_cabeza(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (10.0, True)])
    await _add_job(test_db_env, world, {0: "active"}, state="downloading")
    await _add_job(test_db_env, world, {0: "active"}, state="downloading")
    capped_head = await _add_job(test_db_env, world, {0: "active"})
    other_head = await _add_job(test_db_env, world, {1: "active"})

    rows = await _claim(test_db_env)

    # A tiene el V mas bajo, pero ya lleva dos en curso (tope = 2).
    assert _claimed_job_ids(rows) == [other_head]
    assert await _job_state(test_db_env, capped_head) == "queued"


async def test_si_nadie_mas_tiene_cabeza_el_tope_por_usuario_se_relaja(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    await _add_job(test_db_env, world, {0: "active"}, state="downloading")
    await _add_job(test_db_env, world, {0: "active"}, state="downloading")
    head = await _add_job(test_db_env, world, {0: "active"})

    assert _claimed_job_ids(await _claim(test_db_env)) == [head]


async def test_una_cabeza_envejecida_pasa_antes_que_un_v_menor(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (10.0, True)])
    await _add_job(test_db_env, world, {0: "active"})
    aged_head = await _add_job(test_db_env, world, {1: "active"}, aged=True)

    assert _claimed_job_ids(await _claim(test_db_env)) == [aged_head]


async def test_una_cabeza_envejecida_respeta_el_tope_por_usuario(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (10.0, True)])
    fresh_head = await _add_job(test_db_env, world, {0: "active"})
    await _add_job(test_db_env, world, {1: "active"}, state="downloading")
    await _add_job(test_db_env, world, {1: "active"}, state="downloading")
    aged_but_capped = await _add_job(test_db_env, world, {1: "active"}, aged=True)

    rows = await _claim(test_db_env)

    assert _claimed_job_ids(rows) == [fresh_head]
    assert await _job_state(test_db_env, aged_but_capped) == "queued"


async def test_una_cabeza_bloqueada_salta_al_usuario_entero_en_esa_llamada(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (10.0, True)])
    blocked_head = await _add_job(test_db_env, world, {0: "active"})
    same_user_next = await _add_job(test_db_env, world, {0: "active"})
    other_head = await _add_job(test_db_env, world, {1: "active"})

    holder = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with holder.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(
                text("SELECT 1 FROM job_requester WHERE job_id = :j FOR UPDATE"),
                {"j": blocked_head},
            )
            rows = await _claim(test_db_env, max_jobs=2)
            await transaction.rollback()
    finally:
        await holder.dispose()

    # NOWAIT falla en la cabeza de A: se salta a A entero (su siguiente job tampoco
    # se mira) y B recibe el hueco. A no paga.
    assert _claimed_job_ids(rows) == [other_head]
    assert await _job_state(test_db_env, blocked_head) == "queued"
    assert await _job_state(test_db_env, same_user_next) == "queued"
    assert await _scheduler_row(test_db_env, world.user_ids[0]) == (0.0, 0, True)
    assert (await _scheduler_row(test_db_env, world.user_ids[1]))[:2] == (11.0, 1)

    # Sin el bloqueo, la siguiente llamada si atiende a A (no hay estado pegado).
    assert _claimed_job_ids(await _claim(test_db_env)) == [blocked_head]


# --- 5. Anclaje perezoso -------------------------------------------------------------


async def test_el_usuario_que_vuelve_se_ancla_al_minimo_de_los_activos_y_el_que_estaba_no(
    test_db_env: Settings, seed_world
) -> None:
    # Con el ritmo en el futuro el bucle no reclama nada: solo se ve el anclaje.
    await _owner_run(
        test_db_env,
        "UPDATE acquisition_scheduler SET next_start_not_before = now() + interval '1 hour' "
        "WHERE id = 1",
    )
    world = await seed_world(
        [
            (5.0, True),  # activo y era activo: el minimo
            (9.0, True),  # activo y era activo: no se le baja al minimo
            (0.0, False),  # vuelve con V por debajo: sube al minimo
            (20.0, False),  # vuelve con V por encima: se queda (greatest)
            (3.0, True),  # ya no tiene nada activo: deja de estar activo, V intacto
        ]
    )
    for index in range(4):
        await _add_job(test_db_env, world, {index: "active"})

    rows = await _claim(test_db_env)

    assert _claimed_job_ids(rows) == []
    states = [await _scheduler_row(test_db_env, user_id) for user_id in world.user_ids]
    assert states == [
        (5.0, 0, True),
        (9.0, 0, True),
        (5.0, 0, True),
        (20.0, 0, True),
        (3.0, 0, False),
    ]


async def test_cada_intento_de_una_llamada_lleva_su_propio_started_at_creciente(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True), (1.0, True), (2.0, True)])
    for index in range(3):
        await _add_job(test_db_env, world, {index: "active"})

    rows = await _claim(test_db_env, max_jobs=3)

    claimed = _claimed_job_ids(rows)
    assert len(claimed) == 3
    started = await _owner_run(
        test_db_env,
        "SELECT job_id, started_at FROM job_attempt WHERE job_id = ANY(:j)",
        {"j": claimed},
    )
    by_job = {row[0]: row[1] for row in started}
    ordered = [by_job[job_id] for job_id in claimed]
    # Mismo instante para todos los intentos de la llamada impediria saber el orden.
    assert all(earlier < later for earlier, later in zip(ordered, ordered[1:], strict=False))
