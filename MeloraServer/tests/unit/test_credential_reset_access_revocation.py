"""M24a-4 S5a: revocar resets de credencial al cambiar el acceso (ADR-0039 A3), sin base."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.audit.entry import AuditAction, AuditActor
from melora.identity import credential_reset_access_revocation as module
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role

NOW = datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc)
USER_ID = uuid.UUID(int=7)
ACTOR = AuditActor.user(user_id=uuid.UUID(int=1), display_name="Owner", role=Role.OWNER)
ROW = {"user_id": uuid.UUID(int=9), "display_name": "Luis", "role": "listener"}


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict]:
        return self._rows


class _Connection:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.executed: list[tuple[object, dict]] = []

    async def execute(self, statement, params):  # type: ignore[no-untyped-def]
        self.executed.append((statement, params))
        return _Result(self.rows)


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    entries: list[object] = []

    async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
        entries.append(entry)

    monkeypatch.setattr(module, "record", fake_record)
    return entries


async def test_on_or_issued_by_revokes_each_live_row_and_audits_it_with_actor_and_cause(
    recorded: list[object],
) -> None:
    connection = _Connection([ROW, ROW])

    count = await module.revoke_credential_resets_on_or_issued_by(
        connection, user_id=USER_ID, actor=ACTOR  # type: ignore[arg-type]
    )

    assert count == 2
    assert connection.executed == [(module._REVOKE_ON_OR_ISSUED_BY_SQL, {"user_id": USER_ID})]
    assert len(recorded) == 2
    entry = recorded[0]
    assert entry.action is AuditAction.USERS_CREDENTIAL_RESET_REVOKED  # type: ignore[attr-defined]
    assert entry.actor is ACTOR  # type: ignore[attr-defined]
    assert entry.target_user.user_id == ROW["user_id"]  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"cause": "access_changed"}  # type: ignore[attr-defined]


async def test_nothing_live_means_nothing_audited(recorded: list[object]) -> None:
    connection = _Connection([])

    assert await module.revoke_credential_resets_on_or_issued_by(
        connection, user_id=USER_ID, actor=ACTOR  # type: ignore[arg-type]
    ) == 0
    assert recorded == []


async def test_an_issuer_who_keeps_users_manage_keeps_the_resets_and_no_query_runs(recorded: list[object]) -> None:
    connection = _Connection([ROW])

    count = await module.revoke_credential_resets_issued_without_authority(
        connection,  # type: ignore[arg-type]
        issuer_id=USER_ID,
        issuer_effective_permissions=ROLE_PACKAGES[Role.ADMIN],
        actor=ACTOR,
    )

    assert count == 0
    assert connection.executed == [] and recorded == []


async def test_an_issuer_without_users_manage_loses_only_the_resets_it_issued(recorded: list[object]) -> None:
    connection = _Connection([ROW])

    count = await module.revoke_credential_resets_issued_without_authority(
        connection,  # type: ignore[arg-type]
        issuer_id=USER_ID,
        issuer_effective_permissions=ROLE_PACKAGES[Role.ADMIN] - {Permission.USERS_MANAGE},
        actor=ACTOR,
    )

    assert count == 1
    assert connection.executed == [(module._REVOKE_ISSUED_BY_SQL, {"user_id": USER_ID})]
    assert "user_id = :user_id" not in str(module._REVOKE_ISSUED_BY_SQL).replace("created_by_user_id = :user_id", "")


@pytest.mark.parametrize("statement", [module._REVOKE_ON_OR_ISSUED_BY_SQL, module._REVOKE_ISSUED_BY_SQL])
def test_only_live_unexpired_rows_are_touched(statement: object) -> None:
    for clause in ("revoked_at IS NULL", "used_at IS NULL", "expires_at > now()"):
        assert clause in str(statement)


@pytest.mark.parametrize("statement", [module._REVOKE_ON_OR_ISSUED_BY_SQL, module._REVOKE_ISSUED_BY_SQL])
def test_expiry_and_revoked_at_use_the_database_clock_like_the_redeem(statement: object) -> None:
    sql = str(statement)
    assert "revoked_at = now()" in sql
    assert ":now" not in sql
