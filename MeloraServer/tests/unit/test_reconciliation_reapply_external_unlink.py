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
from melora.lastfm.signal_purge import PUBLISHED_AFTER_UNLINK

ALICE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def _digest(user_id: uuid.UUID) -> bytes:
    return hashlib.sha256(user_id.bytes).digest()


async def _fake_purge_and_publish(connection, user_id, published_after, *, always_notify):
    connection.deleted.append(("purge_and_publish", user_id))
    connection.purge_args.append((published_after, always_notify))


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
    monkeypatch.setattr(reconciliation_reapply, "purge_and_publish", _fake_purge_and_publish)
    monkeypatch.setattr(reconciliation_reapply, "delete_generated_data", _fake_delete_generated_data)
    monkeypatch.setattr(reconciliation_reapply, "purge_loved_data", _fake_purge_loved_data)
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


EVERY_STEP_OF_A_LIVE_UNLINK = [
    "scrobble_outbox",
    "lastfm_love_queue",
    "lastfm_love_sent",
    "purge_and_publish",
    "generated_data",
    "loved_data",
    "lastfm_link",
    "lastfm_link_pending",
]


def test_reapplying_reaches_the_same_final_state_as_a_live_unlink() -> None:
    """Cada tabla y cada purga que toca `LastFmLinkStore.unlink`, en el mismo orden; Bob no se toca."""
    connection = _FakeConnection([ALICE_ID, BOB_ID])
    result = _run(connection, [_unlink_line(ALICE_ID, {"provider": "lastfm"})])
    assert connection.deleted == [(step, ALICE_ID) for step in EVERY_STEP_OF_A_LIVE_UNLINK]
    assert connection.purge_args == [(PUBLISHED_AFTER_UNLINK, True)]
    assert result.external_accounts_unlinked == 1
    assert result.skipped_unknown_subject == 0


def test_the_statements_are_the_ones_the_live_unlink_uses() -> None:
    """Una sola lista: si el vivo cambia de sentencia, la reaplicacion la cambia con el."""
    import inspect

    from melora.lastfm import link_store

    live_source = inspect.getsource(link_store.LastFmLinkStore.unlink)
    for name in ("_DELETE_ALL_SCROBBLES", "_DELETE_LOVE_QUEUE", "_DELETE_LOVE_SENT", "_DELETE_LINK", "_DELETE_PENDING"):
        assert name in live_source
        assert getattr(reconciliation_reapply, name) is getattr(link_store, name)


def test_a_failure_midway_propagates_so_the_transaction_rolls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(_connection, _user_id) -> None:
        raise RuntimeError("fallo en la purga")

    monkeypatch.setattr(reconciliation_reapply, "purge_loved_data", boom)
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
