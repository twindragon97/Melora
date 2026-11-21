"""El orquestador de la reconciliacion (M25 P4): orden, fallo marcado, ficha de exclusion y latido.

Los nueve pasos se sustituyen por dobles que anotan la llamada: lo que se prueba es el ORDEN y el manejo del fallo,
no cada paso (que tiene sus propias pruebas).
"""

from __future__ import annotations

import asyncio
import types
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from melora.backup import reconciliation_run as run_module
from melora.backup.reconciliation_claim import ERROR_CODE_PATTERN, ClaimResult, ReconciliationClaimLost

pytestmark = pytest.mark.asyncio


class _Connection:
    async def rollback(self) -> None:
        return None


class _Engine:
    @asynccontextmanager
    async def begin(self):
        yield _Connection()

    @asynccontextmanager
    async def connect(self):
        yield _Connection()


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.failed: list[tuple[int, str]] = []
        self.fail_at: str | None = None
        self.claim = ClaimResult(claimed=True)
        self.lose_claim_at: str | None = None

    def _hit(self, name: str) -> None:
        self.calls.append(name)
        if self.fail_at == name:
            raise RuntimeError("secreto: ana@example.com /ruta/privada")
        if self.lose_claim_at == name:
            raise ReconciliationClaimLost("perdida")


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()

    async def claim(engine, *, claimant, lease_seconds):
        rec.calls.append("claim")
        return rec.claim

    async def assert_held(connection, *, claimant):
        rec._hit("assert_held")

    async def mark_failed(engine, *, claimant, step, error_code):
        rec.failed.append((step, error_code))

    async def heartbeat(engine, *, claimant, lease_seconds):
        rec.calls.append("heartbeat")

    async def append(engine, journal_file):
        rec._hit("2")
        return 0

    async def restore(connection, records):
        rec._hit("3")
        return types.SimpleNamespace(inserted=2)

    async def contain(connection, keyring, records):
        rec._hit("4")
        return types.SimpleNamespace(pseudonyms_by_user_id={}, users_disabled=1)

    async def reapply(connection, keyring, fields, resurrected):
        rec._hit("4b")
        return types.SimpleNamespace(
            statuses_applied=0, roles_applied=0, permission_diffs_applied=0,
            skipped_unknown_subject=0, skipped_resurrected=0,
        )

    async def purge(engine, user_ids):
        rec._hit("5")

    async def retention(engine):
        rec._hit("6")

    async def verify(connection, keyring, records):
        rec._hit("7")

    async def replay(engine, fields):
        rec._hit("8-replay")
        return types.SimpleNamespace(replayed=3)

    async def close(engine, *, claimant, instance_directory, counts):
        rec._hit("8-close")
        rec.counts = counts

    def read_records(journal_file, keyring):
        rec._hit("1")
        return []

    def read_fields(journal_file):
        rec.calls.append("read-fields")
        return []

    for name, value in {
        "claim_reconciliation": claim, "assert_claim_held": assert_held, "mark_failed": mark_failed,
        "heartbeat": heartbeat, "append_missing_tombstones": append, "restore_tombstones": restore,
        "contain_resurrected_identities": contain, "reapply_security_state": reapply,
        "purge_resurrected_identities": purge,
        "apply_audit_retention": retention, "verify_no_residue": verify,
        "replay_journal_into_mirror": replay, "close_reconciliation": close,
        "read_effective_records": read_records, "read_journal_fields": read_fields,
    }.items():
        monkeypatch.setattr(run_module, name, value)
    return rec


async def _run(**overrides):
    return await run_module.run_reconciliation(
        _Engine(), object(), instance_directory=Path("/x"),
        claimant="test", heartbeat_period_seconds=3600, **overrides,
    )


async def test_the_steps_run_in_the_documented_order(steps: _Recorder) -> None:
    outcome = await _run()

    assert outcome.completed
    assert [c for c in steps.calls if c != "assert_held"] == [
        "claim", "1", "2", "3", "4", "read-fields", "4b", "5", "6", "7", "8-replay", "8-close",
    ]
    assert (steps.counts.generations_replayed, steps.counts.tombstones_restored, steps.counts.users_disabled) == (3, 2, 1)
    assert steps.failed == []


async def test_a_step_5_failure_marks_failed_with_step_5_and_a_valid_code_and_raises(steps: _Recorder) -> None:
    steps.fail_at = "5"

    with pytest.raises(RuntimeError):
        await _run()

    assert len(steps.failed) == 1
    step, code = steps.failed[0]
    assert step == 5
    assert ERROR_CODE_PATTERN.fullmatch(code)
    assert "ana@example.com" not in code
    assert "8-close" not in steps.calls


async def test_every_step_failure_marks_its_own_step_and_never_closes(steps: _Recorder) -> None:
    expected_steps = {"1": 1, "2": 2, "3": 3, "4": 4, "4b": 4, "6": 6, "7": 7, "8-replay": 8, "8-close": 8}
    for name, expected_step in expected_steps.items():
        steps.fail_at, steps.failed, steps.calls = name, [], []
        with pytest.raises(RuntimeError):
            await _run()
        assert [s for s, _ in steps.failed] == [expected_step], name


async def test_step_4b_fails_as_step_4_with_its_own_code(steps: _Recorder) -> None:
    steps.fail_at = "4b"
    with pytest.raises(RuntimeError):
        await _run()
    assert steps.failed == [(4, "security_reapply_failed")]


async def test_no_error_code_the_orchestrator_can_emit_violates_the_check() -> None:
    assert set(run_module.STEP_ERROR_CODES) == set(range(1, 9)) | {"4b"}
    for code in run_module.STEP_ERROR_CODES.values():
        assert ERROR_CODE_PATTERN.fullmatch(code), code
    assert len(set(run_module.STEP_ERROR_CODES.values())) == 9


async def test_a_claim_lost_midway_aborts_instead_of_writing_on_and_is_not_marked(steps: _Recorder) -> None:
    steps.lose_claim_at = "assert_held"  # la ficha de exclusion del paso 3

    with pytest.raises(ReconciliationClaimLost):
        await _run()

    assert "3" not in steps.calls
    assert "5" not in steps.calls and "8-close" not in steps.calls
    assert steps.failed == []


async def test_a_claim_held_by_another_replica_is_not_an_error_and_touches_nothing(steps: _Recorder) -> None:
    steps.claim = ClaimResult(claimed=False, held_by="api-1-abcd")

    outcome = await _run()

    assert (outcome.completed, outcome.held_by) == (False, "api-1-abcd")
    assert steps.calls == ["claim"]


async def test_the_heartbeat_renews_while_running_and_then_stops_for_good(
    steps: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_purge(engine, user_ids):
        await asyncio.sleep(0.2)

    monkeypatch.setattr(run_module, "purge_resurrected_identities", slow_purge)

    await run_module.run_reconciliation(
        _Engine(), object(), instance_directory=Path("/x"),
        claimant="test", heartbeat_period_seconds=0.02,
    )

    beats = steps.calls.count("heartbeat")
    assert beats >= 2
    await asyncio.sleep(0.1)
    assert steps.calls.count("heartbeat") == beats, "el latido siguio vivo tras terminar"
    assert _live_heartbeat_tasks() == []


async def test_the_heartbeat_stops_for_good_when_a_step_fails(steps: _Recorder) -> None:
    steps.fail_at = "3"

    with pytest.raises(RuntimeError):
        await run_module.run_reconciliation(
            _Engine(), object(), instance_directory=Path("/x"),
            claimant="test", heartbeat_period_seconds=0.01,
        )

    assert _live_heartbeat_tasks() == []


async def test_the_heartbeat_stops_for_good_when_the_run_is_cancelled(
    steps: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def blocked_purge(engine, user_ids):
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(run_module, "purge_resurrected_identities", blocked_purge)

    task = asyncio.ensure_future(
        run_module.run_reconciliation(
            _Engine(), object(), instance_directory=Path("/x"),
            claimant="test", heartbeat_period_seconds=0.01,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)
    assert _live_heartbeat_tasks(), "la prueba no ha arrancado el latido"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)

    assert _live_heartbeat_tasks() == [], "queda una tarea de latido viva tras cancelar"
    assert steps.failed == []


def _live_heartbeat_tasks() -> list[asyncio.Task]:
    return [
        task for task in asyncio.all_tasks()
        if not task.done() and "_heartbeat_loop" in repr(task.get_coro())
    ]
