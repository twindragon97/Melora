"""Paso 4b, operacion `credential_changed` (M25 P6): quien cambio la contrasena DESPUES de la copia queda `must_change`.

La copia trae el hash antiguo y el diario no lleva el hash (D-88): lo unico seguro es marcar al sujeto.
Unitaria, con una conexion falsa que lleva el `credential_state` de cada usuario.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from types import SimpleNamespace

import pytest

from melora.backup import reconciliation_reapply
from melora.backup.reconciliation_reapply import reapply_security_state
from melora.platform.security_journal.reapply_plan import MarkCredentialMustChange, plan_security_reapply

ALICE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def _digest(user_id: uuid.UUID) -> bytes:
    return hashlib.sha256(user_id.bytes).digest()


class _Result:
    def __init__(self, rows: list, rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def all(self) -> list:
        return self._rows

    def scalar_one(self) -> int:
        return self._rows[0]


class _FakeConnection:
    def __init__(self, states: dict[uuid.UUID, str]) -> None:
        self.states = states

    async def execute(self, statement, params=None) -> _Result:
        sql = str(statement)
        if sql.startswith("UPDATE app_user SET credential_state = 'must_change'"):
            if self.states[params["user_id"]] == "must_change":
                return _Result([], 0)
            self.states[params["user_id"]] = "must_change"
            return _Result([], 1)
        if "digest_key_version IS NULL" in sql:
            return _Result([0])
        if "DISTINCT digest_key_version" in sql:
            return _Result([SimpleNamespace(digest_key_version=1)])
        if sql == "SELECT id FROM app_user":
            return _Result([SimpleNamespace(id=user_id) for user_id in self.states])
        raise AssertionError(f"SQL inesperado en el paso 4b: {sql}")


@pytest.fixture(autouse=True)
def _stub_keyring_and_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    async def journal_generation(_connection) -> int:
        return 3

    monkeypatch.setattr(reconciliation_reapply, "read_journal_generation", journal_generation)
    monkeypatch.setattr(
        reconciliation_reapply, "compute_subject_digest", lambda _keyring, user_id, key_version: _digest(user_id)
    )


def _line(user_id: uuid.UUID, generation: int = 5, payload: object = None) -> dict:
    return {
        "generation": generation,
        "kind": "credential_changed",
        "subject_digest": _digest(user_id).hex(),
        "digest_key_version": 1,
        "payload": {"via": "password_change"} if payload is None else payload,
        "at": "2026-11-20T10:00:00+00:00",
    }


def _run(connection: _FakeConnection, journal: list[dict], resurrected: frozenset[uuid.UUID] = frozenset()):
    keyring = SimpleNamespace(versions=(1,))
    return asyncio.run(reapply_security_state(connection, keyring, journal, resurrected))


def test_a_valid_payload_plans_one_mark_operation() -> None:
    operations = plan_security_reapply([_line(ALICE_ID, generation=5)], journal_generation=3)
    assert len(operations) == 1
    assert isinstance(operations[0], MarkCredentialMustChange)
    assert operations[0].generation == 5


def test_a_line_not_after_the_backup_counter_plans_nothing() -> None:
    assert plan_security_reapply([_line(ALICE_ID, generation=3)], journal_generation=3) == []


def test_a_non_object_payload_fails_closed() -> None:
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    with pytest.raises(JournalReconciliationError):
        plan_security_reapply([_line(ALICE_ID, payload=["x"])], journal_generation=3)


def test_a_credential_change_after_the_backup_leaves_the_user_marked_and_only_that_user() -> None:
    connection = _FakeConnection({ALICE_ID: "ok", BOB_ID: "ok"})
    result = _run(connection, [_line(ALICE_ID)])
    assert connection.states == {ALICE_ID: "must_change", BOB_ID: "ok"}
    assert result.credentials_marked_must_change == 1
    assert (result.roles_applied, result.statuses_applied, result.permission_diffs_applied) == (0, 0, 0)
    assert result.skipped_protected_owner == 0


def test_a_user_already_marked_is_not_counted_again() -> None:
    connection = _FakeConnection({ALICE_ID: "must_change"})
    result = _run(connection, [_line(ALICE_ID, generation=5), _line(ALICE_ID, generation=6)])
    assert connection.states[ALICE_ID] == "must_change"
    assert result.credentials_marked_must_change == 0


def test_two_changes_of_the_same_user_count_once() -> None:
    connection = _FakeConnection({ALICE_ID: "ok"})
    result = _run(connection, [_line(ALICE_ID, generation=5), _line(ALICE_ID, generation=6)])
    assert result.credentials_marked_must_change == 1


def test_a_resurrected_identity_is_not_marked_and_is_counted_as_skipped() -> None:
    connection = _FakeConnection({ALICE_ID: "ok"})
    result = _run(connection, [_line(ALICE_ID)], frozenset({ALICE_ID}))
    assert connection.states[ALICE_ID] == "ok"
    assert result.credentials_marked_must_change == 0
    assert result.skipped_resurrected == 1


def test_a_subject_that_no_longer_exists_is_skipped_and_counted() -> None:
    connection = _FakeConnection({BOB_ID: "ok"})
    result = _run(connection, [_line(ALICE_ID)])
    assert connection.states == {BOB_ID: "ok"}
    assert result.skipped_unknown_subject == 1
    assert result.credentials_marked_must_change == 0
