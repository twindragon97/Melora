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
from melora.backup.reconciliation_reapply import ReapplyResult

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
        self.lose_claim_after: str | None = None  # la comprobacion que sigue a esta llamada
        self.error: Exception | None = None
        self.unlinked = 4000  # lo que dice el paso 4b que desvinculo

    def _hit(self, name: str) -> None:
        previous = self.calls[-1] if self.calls else None
        self.calls.append(name)
        if name == "assert_held" and previous is not None and previous == self.lose_claim_after:
            raise ReconciliationClaimLost("perdida")
        if self.fail_at == name:
            raise self.error or RuntimeError("secreto: ana@example.com /ruta/privada")
        if self.lose_claim_at == name:
            raise ReconciliationClaimLost("perdida")


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()

    async def claim(engine, *, claimant, instance_directory, keyring, lease_seconds):
        rec.calls.append("claim")
        if rec.fail_at == "claim":
            raise rec.error or RuntimeError("secreto: ana@example.com /ruta/privada")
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
        # La clase REAL y no un `SimpleNamespace`: un doble con la forma copiada a mano no falla cuando el
        # resultado gana un campo, se limita a no tenerlo, y el fallo aparece lejos (paso 8, `AttributeError`).
        # Con el dataclass, añadir un campo rompe aqui mismo y con el nombre delante.
        return ReapplyResult(
            statuses_applied=1, roles_applied=2, permission_diffs_applied=3,
            skipped_unknown_subject=10, skipped_resurrected=20, skipped_protected_owner=300,
            external_accounts_unlinked=rec.unlinked, credentials_marked_must_change=50000,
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


async def test_the_audited_counts_keep_protected_owner_skips_apart_from_the_other_skips(steps: _Recorder) -> None:
    """Valores distintos por contador (10, 20, 300): quitar un termino de la suma, o volver a mezclar el del Owner
    protegido en `reapply_skipped`, cambia un numero y la prueba se pone roja."""
    await _run()

    counts = steps.counts
    assert (counts.statuses_reapplied, counts.roles_reapplied, counts.permission_diffs_reapplied) == (1, 2, 3)
    assert counts.reapply_skipped == 30
    assert counts.reapply_protected_owner_skipped == 300


async def test_the_external_account_unlinks_reach_the_step_8_counts(steps: _Recorder) -> None:
    await _run()

    assert steps.counts.external_accounts_unlinked == 4000
    assert steps.counts.credentials_marked_must_change == 50000


async def test_reapplying_unlink_lines_writes_no_purge_pending_marker(steps: _Recorder, tmp_path: Path) -> None:
    """Una desvinculacion normal de usuario deja la misma linea que un purgado de instancia: no prueba un purgado.
    El directorio es real a proposito: cualquier fichero que la reconciliacion deje en el aparece aqui."""
    await run_module.run_reconciliation(
        _Engine(), object(), instance_directory=tmp_path, claimant="test", heartbeat_period_seconds=3600
    )

    assert steps.counts.external_accounts_unlinked == 4000
    assert list(tmp_path.iterdir()) == []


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


_LEAK_MARK = "PSEUDONYM-MARK-7f3a9"


class _DriverError(Exception):
    """Lo que `error.orig` es en la vida real: lleva el DETAIL del servidor y el SQLSTATE."""

    sqlstate = "23514"


def _database_error_with_detail() -> Exception:
    from sqlalchemy.exc import IntegrityError

    detail = f'new row for relation "app_user" violates check constraint\nDETAIL:  Failing row contains ({_LEAK_MARK}, ana)'
    return IntegrityError("INSERT ...", {}, _DriverError(detail))


@pytest.mark.parametrize("step_name", ["1", "2", "3", "4", "4b", "5", "6", "7", "8-replay", "8-close"])
@pytest.mark.parametrize("make_error", [_database_error_with_detail, lambda: OSError(_LEAK_MARK), lambda: KeyError(_LEAK_MARK)])
async def test_no_step_can_leak_its_error_content_into_the_message_or_the_traceback(
    steps: _Recorder, caplog: pytest.LogCaptureFixture, step_name: str, make_error
) -> None:
    import traceback

    steps.fail_at, steps.error = step_name, make_error()

    with pytest.raises(run_module.ReconciliationStepError) as raised:
        await _run()

    # El traceback COMPLETO, no solo `str`: ahi es donde se ve si falta `from None`.
    full = "".join(traceback.format_exception(raised.value))
    assert _LEAK_MARK not in full
    assert "ana@example.com" not in full
    assert _LEAK_MARK not in caplog.text
    assert "en el paso" in str(raised.value)


async def test_the_sanitized_message_carries_only_step_class_and_sqlstate(steps: _Recorder) -> None:
    steps.fail_at, steps.error = "5", _database_error_with_detail()
    with pytest.raises(run_module.ReconciliationStepError) as raised:
        await _run()
    assert str(raised.value) == "la reconciliacion fallo en el paso 5 (IntegrityError, sqlstate=23514)"


async def test_subsystem_errors_pass_through_untouched_and_are_marked_failed(steps: _Recorder) -> None:
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    steps.fail_at, steps.error = "3", JournalReconciliationError("mensaje propio")
    with pytest.raises(JournalReconciliationError, match="mensaje propio"):
        await _run()
    assert [s for s, _ in steps.failed] == [3]


async def test_no_error_code_the_orchestrator_can_emit_violates_the_check() -> None:
    assert set(run_module.STEP_ERROR_CODES) == set(range(0, 9)) | {"4b"}
    for code in run_module.STEP_ERROR_CODES.values():
        assert ERROR_CODE_PATTERN.fullmatch(code), code
    assert len(set(run_module.STEP_ERROR_CODES.values())) == 10


@pytest.mark.parametrize("make_error", [_database_error_with_detail, lambda: OSError(_LEAK_MARK), lambda: KeyError(_LEAK_MARK)])
async def test_a_claim_failure_is_sanitized_without_cause_and_marks_nothing(steps: _Recorder, make_error) -> None:
    import traceback

    steps.fail_at, steps.error = "claim", make_error()

    with pytest.raises(run_module.ReconciliationStepError) as raised:
        await _run()

    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert _LEAK_MARK not in "".join(traceback.format_exception(raised.value))
    assert "en el paso 0" in str(raised.value)
    assert steps.failed == []
    assert steps.calls == ["claim"]


async def test_a_claim_lost_midway_aborts_instead_of_writing_on_and_is_not_marked(steps: _Recorder) -> None:
    steps.lose_claim_at = "assert_held"  # la ficha de exclusion del paso 3

    with pytest.raises(ReconciliationClaimLost):
        await _run()

    assert "3" not in steps.calls
    assert "5" not in steps.calls and "8-close" not in steps.calls
    assert steps.failed == []


async def test_a_claim_lost_before_step_8_means_the_mirror_is_not_written(steps: _Recorder) -> None:
    steps.lose_claim_after = "7"  # la comprobacion del paso 8, la primera tras la verificacion del paso 7

    with pytest.raises(ReconciliationClaimLost):
        await _run()

    assert "7" in steps.calls
    assert "8-replay" not in steps.calls and "8-close" not in steps.calls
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
