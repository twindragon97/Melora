"""Paso 4b, operacion `external_account_unlinked` (M25 P6): la reaplicacion ELIMINA la credencial que la copia trajo.

Unitaria, con una conexion falsa que registra el SQL: la prueba contra la base real vive en `tests/integration`.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from types import SimpleNamespace

import pytest

from melora.backup import reconciliation_reapply
from melora.backup.reconciliation_reapply import reapply_security_state
from melora.lastfm import link_store
from melora.lastfm.signal_purge import PUBLISHED_AFTER_UNLINK

ALICE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def _digest(user_id: uuid.UUID) -> bytes:
    return hashlib.sha256(user_id.bytes).digest()


async def _fake_purge_and_publish(connection, user_id, published_after, *, always_notify):
    connection.deleted.append(("purge_and_publish", user_id))
    connection.purge_args.append((published_after, always_notify))
    return SimpleNamespace(signals=0, syncs=0)


async def _fake_delete_generated_data(connection, user_id) -> None:
    connection.deleted.append(("generated_data", user_id))


async def _fake_purge_loved_data(connection, user_id) -> None:
    connection.deleted.append(("loved_data", user_id))


class _Result:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def all(self) -> list:
        return self._rows

    def scalar_one(self) -> int:
        return self._rows[0]

    rowcount = 0

    def first(self) -> None:
        return None


class _FakeConnection:
    def __init__(self, user_ids: list[uuid.UUID]) -> None:
        self._user_ids = user_ids
        self.deleted: list[tuple[str, uuid.UUID]] = []
        self.purge_args: list[tuple[tuple[str, str], bool]] = []

    async def execute(self, statement, params=None) -> _Result:
        sql = str(statement)
        if sql.startswith("DELETE FROM"):
            self.deleted.append((sql.split()[2], params["user_id"]))
            return _Result([])
        if "digest_key_version IS NULL" in sql:
            return _Result([0])
        if "DISTINCT digest_key_version" in sql:
            return _Result([SimpleNamespace(digest_key_version=1)])
        if sql == "SELECT id FROM app_user":
            return _Result([SimpleNamespace(id=user_id) for user_id in self._user_ids])
        raise AssertionError(f"SQL inesperado en el paso 4b: {sql}")


@pytest.fixture(autouse=True)
def _stub_keyring_and_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    async def journal_generation(_connection) -> int:
        return 0

    monkeypatch.setattr(reconciliation_reapply, "read_journal_generation", journal_generation)
    monkeypatch.setattr(link_store, "purge_and_publish", _fake_purge_and_publish)
    monkeypatch.setattr(link_store, "delete_generated_data", _fake_delete_generated_data)
    monkeypatch.setattr(link_store, "purge_loved_data", _fake_purge_loved_data)
    monkeypatch.setattr(
        reconciliation_reapply, "compute_subject_digest", lambda _keyring, user_id, key_version: _digest(user_id)
    )


def _unlink_line(user_id: uuid.UUID, payload: dict, generation: int = 5) -> dict:
    return {
        "generation": generation,
        "kind": "external_account_unlinked",
        "subject_digest": _digest(user_id).hex(),
        "digest_key_version": 1,
        "payload": payload,
        "at": "2026-11-20T10:00:00+00:00",
    }


def _run(connection: _FakeConnection, journal: list[dict], resurrected: frozenset[uuid.UUID] = frozenset()):
    keyring = SimpleNamespace(versions=(1,))
    return asyncio.run(reapply_security_state(connection, keyring, journal, resurrected))


def test_reapplying_runs_the_shared_sequence_for_the_subject_only() -> None:
    """Misma secuencia que el vivo: se mide ejecutando la funcion compartida, sin una lista propia. Bob no se toca."""
    from melora.lastfm.link_store import purge_lastfm_user_data

    expected = _FakeConnection([ALICE_ID, BOB_ID])
    asyncio.run(purge_lastfm_user_data(expected, ALICE_ID, purge_user_data=True))
    assert expected.deleted  # la funcion compartida hizo algo

    connection = _FakeConnection([ALICE_ID, BOB_ID])
    result = _run(connection, [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert connection.deleted == expected.deleted
    assert connection.purge_args == expected.purge_args == [(PUBLISHED_AFTER_UNLINK, True)]
    assert {user_id for _, user_id in connection.deleted} == {ALICE_ID}
    assert result.external_accounts_unlinked == 1
    assert result.skipped_unknown_subject == 0


def test_the_reapply_calls_the_shared_purge_with_user_data_always(monkeypatch: pytest.MonkeyPatch) -> None:
    """Llama a la funcion compartida (no repite la secuencia) y purga datos aunque no haya fila de vinculo."""
    import inspect

    calls: list[tuple[uuid.UUID, bool]] = []

    async def recorder(_connection, user_id, *, purge_user_data):
        calls.append((user_id, purge_user_data))

    monkeypatch.setattr(reconciliation_reapply, "purge_lastfm_user_data", recorder)
    _run(_FakeConnection([ALICE_ID]), [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert calls == [(ALICE_ID, True)]
    source = inspect.getsource(reconciliation_reapply)
    for repeated in ("_DELETE_", "purge_loved_data", "purge_and_publish", "delete_generated_data"):
        assert repeated not in source


def test_a_failure_midway_propagates_so_the_transaction_rolls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(_connection, _user_id) -> None:
        raise RuntimeError("fallo en la purga")

    monkeypatch.setattr(link_store, "purge_loved_data", boom)
    connection = _FakeConnection([ALICE_ID])
    with pytest.raises(RuntimeError):
        _run(connection, [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert ("lastfm_link", ALICE_ID) not in connection.deleted


def test_a_resurrected_identity_is_not_reapplied_and_is_counted() -> None:
    connection = _FakeConnection([ALICE_ID])
    result = _run(connection, [_unlink_line(ALICE_ID, {"provider": "lastfm"})], frozenset({ALICE_ID}))
    assert connection.deleted == []
    assert result.external_accounts_unlinked == 0
    assert result.skipped_resurrected == 1


def test_a_subject_that_no_longer_exists_is_skipped_and_counted() -> None:
    connection = _FakeConnection([BOB_ID])
    result = _run(connection, [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert connection.deleted == []
    assert result.skipped_unknown_subject == 1


def test_an_unlink_never_counts_as_a_role_or_status_write() -> None:
    """No entra en el invariante final del Owner: no escribe rol, estado ni permisos."""
    result = _run(_FakeConnection([ALICE_ID]), [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert (result.roles_applied, result.statuses_applied, result.permission_diffs_applied) == (0, 0, 0)
    assert result.skipped_protected_owner == 0


def test_a_malformed_payload_fails_closed_and_deletes_nothing() -> None:
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    connection = _FakeConnection([ALICE_ID])
    with pytest.raises(JournalReconciliationError):
        _run(connection, [_unlink_line(ALICE_ID, {"provider": "spotify"})])
    assert connection.deleted == []
