"""Migracion 0066 (M24c-1b S2a): el trigger de `acquisition_scheduler` emite `melora_scheduler` contra `melora_ci`.

La escucha es un `LISTEN` real en una conexion asyncpg aparte (como `test_progress_notify_cadence`). Cada escritura se
confirma desde el propietario y se espera un margen antes de contar los avisos.

`acquisition_scheduler` es una fila unica compartida: la fixture `_scheduler` de `test_scheduler_report` restaura sus
valores y su estado al terminar cada prueba. Deja la base en `head` al terminar.
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version
from tests.integration.test_scheduler_claim import _owner_run
from tests.integration.test_scheduler_report import (  # noqa: F401  (_scheduler y seed_world son fixtures)
    _report,
    _scheduler,
    _start,
    _state,
    seed_world,
)

PREVIOUS = "0065_user_delete_grants"
_CHANNEL = "melora_scheduler"
_TRIGGER = "tr_acquisition_scheduler_notify"
_SETTLE_SECONDS = 0.5

# Estado base con las cinco columnas en un valor conocido; cada caso cambia solo una.
_BASELINE_SQL = (
    "UPDATE acquisition_scheduler SET admin_paused_at = NULL, max_parallel_jobs = 2, brake_level = 1, "
    "brake_until = now() + interval '1 hour', brake_reason = 'rate_limited' WHERE id = 1"
)
# En `head` la 0067 ya creo `admin_paused_by`; la base de 0065 (tras el downgrade) no la tiene, por eso hay dos.
_BASELINE_AT_HEAD_SQL = _BASELINE_SQL.replace(
    "SET admin_paused_at = NULL,", "SET admin_paused_at = NULL, admin_paused_by = NULL,"
)
# Si alguien cambia el principio de `_BASELINE_SQL`, el `replace` no aplicaría y no se notaría.
assert "admin_paused_by = NULL" in _BASELINE_AT_HEAD_SQL
_EACH_NOTIFY_COLUMN = [
    "admin_paused_at = now()",
    "max_parallel_jobs = 3",
    "brake_level = 2",
    "brake_until = now() + interval '2 hours'",
    "brake_reason = 'bot_check'",
]
_NEVER_NOTIFY = [
    "next_start_not_before = now()",
    "clean_since_brake = 7",
    "last_signal_at = now()",
    "brake_signal_jobs = ARRAY[gen_random_uuid()]",
    "unavailable_streak_jobs = ARRAY[gen_random_uuid()]",
    "max_queue_wait_s = max_queue_wait_s + 1",
    # Las cinco columnas reasignadas al mismo valor.
    "admin_paused_at = admin_paused_at, max_parallel_jobs = max_parallel_jobs, brake_level = brake_level, "
    "brake_until = brake_until, brake_reason = brake_reason",
    "max_parallel_jobs = 2, brake_level = 1, brake_reason = 'rate_limited'",
]


async def _listen(settings: Settings, received: list[str]) -> asyncpg.Connection:
    credentials = settings.db_app
    connection = await asyncpg.connect(
        user=credentials.user,
        password=credentials.password,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        timeout=10,
    )

    def on_message(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        received.append(payload)

    await connection.add_listener(_CHANNEL, on_message)
    return connection


async def _notices_while(settings: Settings, action) -> list[str]:
    """Avisos recibidos mientras `action()` (una corrutina) escribe y confirma."""
    received: list[str] = []
    connection = await _listen(settings, received)
    try:
        await action()
        await asyncio.sleep(_SETTLE_SECONDS)
    finally:
        await connection.close()
    return received


async def _update_notices(settings: Settings, assignment: str) -> list[str]:
    async def action() -> None:
        await _owner_run(settings, f"UPDATE acquisition_scheduler SET {assignment} WHERE id = 1")

    return await _notices_while(settings, action)


async def _trigger_count(settings: Settings) -> int:
    rows = await _owner_run(settings, "SELECT count(*) FROM pg_trigger WHERE tgname = :n", {"n": _TRIGGER})
    return rows[0][0]


async def _function_count(settings: Settings) -> int:
    rows = await _owner_run(
        settings, "SELECT count(*) FROM pg_proc WHERE proname = 'melora_scheduler_notify'"
    )
    return rows[0][0]


async def test_0066_cada_una_de_las_cinco_columnas_emite_un_aviso_sin_carga(test_db_env: Settings) -> None:
    await apply_migrations()
    for assignment in _EACH_NOTIFY_COLUMN:
        await _owner_run(test_db_env, _BASELINE_AT_HEAD_SQL)
        assert await _update_notices(test_db_env, assignment) == [""], assignment


async def test_0066_otras_columnas_y_los_updates_sin_cambio_no_emiten(test_db_env: Settings) -> None:
    await apply_migrations()
    await _owner_run(test_db_env, _BASELINE_AT_HEAD_SQL)
    for assignment in _NEVER_NOTIFY:
        assert await _update_notices(test_db_env, assignment) == [], assignment


async def test_0066_el_freno_escrito_por_la_funcion_de_reclamacion_emite_un_aviso(
    test_db_env: Settings, seed_world
) -> None:
    await apply_migrations()
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    assert (await _state(test_db_env))["brake_level"] == 0

    async def action() -> None:
        await _report(test_db_env, job_id, attempt_no, "rate_limited")

    # La funcion SECURITY DEFINER (0036) la ejecuta el rol del worker, que no es el dueno de la tabla.
    assert await _notices_while(test_db_env, action) == [""]
    assert (await _state(test_db_env))["brake_level"] == 1


async def test_0066_downgrade_quita_el_trigger_y_upgrade_lo_devuelve(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        assert await _trigger_count(test_db_env) == 1
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        assert await _trigger_count(test_db_env) == 0
        assert await _function_count(test_db_env) == 0
        await _owner_run(test_db_env, _BASELINE_SQL)
        assert await _update_notices(test_db_env, "brake_level = 2") == []

        await apply_migrations()
        assert await _trigger_count(test_db_env) == 1
        assert await _function_count(test_db_env) == 1
        await _owner_run(test_db_env, _BASELINE_AT_HEAD_SQL)
        assert await _update_notices(test_db_env, "brake_level = 2") == [""]
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
