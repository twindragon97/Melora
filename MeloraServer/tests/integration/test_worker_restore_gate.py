"""M25 P4 ronda dos: el worker no trabaja con la compuerta de restauración cerrada (ADR-0010 3.3.2).

Todas las pruebas de comportamiento arrancan `worker.main.run` de verdad y miran el **efecto**: que el
trabajo que el worker haría (reclamar un job, purgar la auditoría) no ocurrió, no que se llamara a tal
función. La compuerta se cierra por cada uno de sus tres caminos (S3 fila, S1 fichero, S2 contador contra
fichero), que son lecturas distintas.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, SUBJECTLESS_KIND, build_line
from melora.platform.security_journal.writer import journal_path
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.worker import main as worker_main

from tests.integration.test_worker_scheduler import (  # noqa: F401  (fixtures autouse)
    _insert_artist,
    _insert_queued_job,
    _insert_user,
    _migrated,
    _owner_execute,
    _owner_rows,
)

pytestmark = pytest.mark.asyncio

_OBSERVATION_SECONDS = 1.0
_TIMEOUT_SECONDS = 10
_PURGED_ACTION = "audit.retention.purged"
_FAR_AHEAD_GENERATION = 999_999


async def _seed_work(settings: Settings) -> uuid.UUID:
    """Una auditoría caducada (la purga la borraría) y un job `queued` (el worker lo reclamaría)."""
    await _owner_execute(settings, "TRUNCATE audit_event")
    await _owner_execute(
        settings,
        "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, "
        "change_summary, retention_days_at_insert) "
        "VALUES (:id, :occurred_at, 'auth.session.revoked', 'succeeded', 'system', "
        "CAST('{}' AS jsonb), 730)",
        {"id": uuid.uuid4(), "occurred_at": datetime.now(timezone.utc) - timedelta(days=800)},
    )
    return await _insert_queued_job(
        settings,
        artist_id=await _insert_artist(settings),
        user_id=await _insert_user(settings, "gate"),
        video_id="gate-job",
        requested_ago_seconds=10,
    )


async def _job_state(settings: Settings, job_id: uuid.UUID) -> dict:
    rows = await _owner_rows(
        settings, "SELECT state, locked_by FROM acquisition_job WHERE id = :id", {"id": job_id}
    )
    return rows[0]


async def _was_purged(settings: Settings) -> bool:
    rows = await _owner_rows(settings, "SELECT 1 FROM audit_event WHERE action = :a", {"a": _PURGED_ACTION})
    return bool(rows)


def _start_worker(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, instance_directory: Path
) -> tuple[asyncio.Task[None], dict[str, asyncio.Event]]:
    captured: dict[str, asyncio.Event] = {}
    monkeypatch.setattr(
        worker_main,
        "_register_shutdown_handlers",
        lambda _loop, stop_event: captured.update(stop_event=stop_event),
    )
    monkeypatch.setattr(worker_main, "security_journal_directory", lambda: instance_directory)
    worker_settings = dataclasses.replace(settings, worker_heartbeat_interval_seconds=0.05)
    return asyncio.create_task(worker_main.run(worker_settings)), captured


async def _stop(task: asyncio.Task[None], captured: dict[str, asyncio.Event]) -> float:
    """Para el worker y devuelve cuánto tardó en salir."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    if "stop_event" in captured:
        captured["stop_event"].set()
    await asyncio.wait_for(task, timeout=_TIMEOUT_SECONDS)
    return loop.time() - started


async def _assert_worker_stays_idle(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, instance_directory: Path, job_id: uuid.UUID
) -> None:
    task, captured = _start_worker(settings, monkeypatch, instance_directory)
    try:
        await asyncio.sleep(_OBSERVATION_SECONDS)
        assert not task.done(), "el worker salió en vez de esperar con la compuerta cerrada"
        assert not await _was_purged(settings), "la purga corrió con la compuerta cerrada"
        job = await _job_state(settings, job_id)
        assert job["state"] == "queued" and job["locked_by"] is None, "se reclamó un job con la compuerta cerrada"
    finally:
        await _stop(task, captured)


async def test_con_la_reconciliacion_pendiente_el_worker_no_trabaja(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    job_id = await _seed_work(test_db_env)
    await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1")
    try:
        await _assert_worker_stays_idle(test_db_env, monkeypatch, tmp_path, job_id)
    finally:
        await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'idle' WHERE id = 1")


async def test_con_el_marcador_s1_el_worker_no_trabaja(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    job_id = await _seed_work(test_db_env)
    (tmp_path / RESTORE_MARKER_NAME).write_text("")
    await _assert_worker_stays_idle(test_db_env, monkeypatch, tmp_path, job_id)


async def test_con_el_diario_por_delante_del_espejo_s2_el_worker_no_trabaja(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    job_id = await _seed_work(test_db_env)
    line, _ = build_line(
        kind=SUBJECTLESS_KIND,
        instance_id=uuid.uuid4(),
        generation=_FAR_AHEAD_GENERATION,
        at=datetime.now(timezone.utc),
        subject_digest=None,
        digest_key_version=None,
        payload={},
        prev=GENESIS_PREV,
    )
    journal_path(tmp_path).write_text(line + "\n", encoding="utf-8")
    await _assert_worker_stays_idle(test_db_env, monkeypatch, tmp_path, job_id)


async def test_el_apagado_saca_al_worker_del_backoff_sin_esperarlo(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1")
    real_wait = worker_main.wait_for_open_restore_gate
    # El backoff real sería de horas: si el apagado no lo interrumpiera, la prueba agotaría su límite.
    monkeypatch.setattr(
        worker_main,
        "wait_for_open_restore_gate",
        lambda *args, **kwargs: real_wait(*args, initial_backoff_seconds=3600, max_backoff_seconds=3600, **kwargs),
    )
    task, captured = _start_worker(test_db_env, monkeypatch, tmp_path)
    try:
        await asyncio.sleep(_OBSERVATION_SECONDS)
        assert not task.done()
    finally:
        elapsed = await _stop(task, captured)
        await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'idle' WHERE id = 1")
    assert elapsed < 2


async def test_al_abrirse_la_compuerta_el_worker_sigue_sin_reiniciar(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await _seed_work(test_db_env)
    await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1")
    real_wait = worker_main.wait_for_open_restore_gate
    monkeypatch.setattr(
        worker_main,
        "wait_for_open_restore_gate",
        lambda *args, **kwargs: real_wait(*args, initial_backoff_seconds=0.05, max_backoff_seconds=0.05, **kwargs),
    )
    task, captured = _start_worker(test_db_env, monkeypatch, tmp_path)
    try:
        await asyncio.sleep(_OBSERVATION_SECONDS)
        assert not await _was_purged(test_db_env), "purgó con la compuerta aún cerrada"
        await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'idle' WHERE id = 1")
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            while not await _was_purged(test_db_env):
                assert not task.done(), "el worker murió al abrirse la compuerta"
                await asyncio.sleep(0.05)
    finally:
        await _stop(task, captured)
        await _owner_execute(test_db_env, "UPDATE restore_reconciliation SET state = 'idle' WHERE id = 1")
        await _owner_execute(test_db_env, "TRUNCATE audit_event")


async def test_permisos_del_worker_sobre_las_tablas_de_la_compuerta(test_db_env: Settings) -> None:
    def privilege(table: str, kind: str) -> str:
        return f"SELECT has_table_privilege('melora_worker', 'public.{table}', '{kind}') AS granted"

    for table in ("restore_reconciliation", "security_journal_state"):
        assert (await _owner_rows(test_db_env, privilege(table, "SELECT")))[0]["granted"] is True
        for kind in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert (await _owner_rows(test_db_env, privilege(table, kind)))[0]["granted"] is False, (table, kind)
    for table in ("security_journal_entry", "user_tombstone"):
        for kind in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            assert (await _owner_rows(test_db_env, privilege(table, kind)))[0]["granted"] is False, (table, kind)
