"""M24a-3 S8a: la función común de revocación por pérdida de autoridad del emisor (sin base)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.audit.entry import AuditAction, AuditActor
from melora.identity import invitation_issuer_revocation as module
from melora.identity.permissions import ROLE_PACKAGES, Role

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
ISSUER_ID = uuid.UUID(int=7)
ACTOR = AuditActor.user(user_id=uuid.UUID(int=1), display_name="Owner", role=Role.OWNER)


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict]:
        return self._rows


class _Connection:
    def __init__(self, pending: list[dict]) -> None:
        self.pending = pending
        self.revoke_params: dict | None = None

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if statement is module._SELECT_PENDING_SQL:
            return _Result(self.pending)
        assert statement is module._REVOKE_SQL
        self.revoke_params = params
        return _Result([row for row in self.pending if row["id"] in params["ids"]])


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    entries: list[object] = []

    async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
        entries.append(entry)

    monkeypatch.setattr(module, "record", fake_record)
    return entries


async def _run(connection: _Connection, role: Role, status: str = "active", permissions=None) -> int:  # type: ignore[no-untyped-def]
    return await module.revoke_invitations_issuer_cannot_offer(
        connection,  # type: ignore[arg-type]
        issuer_id=ISSUER_ID,
        issuer_status=status,
        issuer_role=role,
        issuer_effective_permissions=ROLE_PACKAGES[role] if permissions is None else permissions,
        actor=ACTOR,
        now=NOW,
    )


async def test_an_issuer_who_is_no_longer_owner_loses_only_the_admin_invitations(recorded: list[object]) -> None:
    admin_invite = {"id": uuid.uuid4(), "offered_role": "admin"}
    listener_invite = {"id": uuid.uuid4(), "offered_role": "listener"}
    connection = _Connection([admin_invite, listener_invite])

    # Admin con `invitations.manage` intacto: conserva la de `listener`, pierde la de `admin`.
    assert await _run(connection, Role.ADMIN) == 1

    assert connection.revoke_params == {"ids": [admin_invite["id"]], "now": NOW}
    (entry,) = recorded
    assert entry.action is AuditAction.INVITATIONS_REVOKE  # type: ignore[attr-defined]
    assert entry.resource.id == admin_invite["id"]  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"role": "admin", "cause": "issuer_lost_authority"}  # type: ignore[attr-defined]


async def test_an_owner_keeps_everything_and_nothing_is_written(recorded: list[object]) -> None:
    connection = _Connection([{"id": uuid.uuid4(), "offered_role": "admin"}])

    assert await _run(connection, Role.OWNER) == 0

    assert connection.revoke_params is None
    assert recorded == []


async def test_a_disabled_issuer_loses_everything(recorded: list[object]) -> None:
    connection = _Connection(
        [{"id": uuid.uuid4(), "offered_role": "listener"}, {"id": uuid.uuid4(), "offered_role": "admin"}]
    )

    assert await _run(connection, Role.OWNER, status="disabled") == 2
    assert len(recorded) == 2
