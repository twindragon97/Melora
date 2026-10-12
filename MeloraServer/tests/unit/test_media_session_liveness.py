"""`MediaSessionLiveness`: el `sid` del ticket contra la tabla `session`.

Con un motor falso que devuelve la fila que se le dé; la consulta real contra
PostgreSQL es trabajo de la prueba de integración.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from melora.media.session_liveness import MediaSessionLiveness
from melora.media.ticket import (
    SESSION_NOT_ALIVE,
    MediaResource,
    MediaTicketClaims,
    MediaTicketRejected,
)
from melora.platform.errors import DatabaseUnavailableError

_NOW = datetime(2026, 10, 12, 12, 0, 0, tzinfo=timezone.utc)
_USER_ID = UUID("11111111-1111-1111-1111-111111111111")
_SESSION_ID = UUID("22222222-2222-2222-2222-222222222222")

_CLAIMS = MediaTicketClaims(
    user_id=_USER_ID,
    session_id=_SESSION_ID,
    resource=MediaResource.AUDIO,
    resource_id="asset-abc",
    profile="original",
    expires_at=_NOW + timedelta(hours=6),
)


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "user_id": _USER_ID,
        "revoked_at": None,
        "expires_at": _NOW + timedelta(days=1),
        "status": "active",
    }
    row.update(overrides)
    return row


class _FakeResult:
    def __init__(self, row: dict[str, object] | None) -> None:
        self._row = row

    def mappings(self) -> "_FakeResult":
        return self

    def first(self) -> dict[str, object] | None:
        return self._row


class _FakeConnection:
    def __init__(self, row: dict[str, object] | None, error: Exception | None) -> None:
        self._row = row
        self._error = error

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, _statement: object, _params: object = None) -> _FakeResult:
        if self._error is not None:
            raise self._error
        return _FakeResult(self._row)


class _FakeEngine:
    def __init__(self, row: dict[str, object] | None, error: Exception | None = None) -> None:
        self._row = row
        self._error = error

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self._row, self._error)

    async def dispose(self) -> None:
        return None


def _liveness(
    row: dict[str, object] | None, error: Exception | None = None
) -> MediaSessionLiveness:
    return MediaSessionLiveness(
        engine=_FakeEngine(row, error),  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )


async def test_a_live_session_returns_the_same_claims() -> None:
    assert await _liveness(_row()).require_alive(_CLAIMS) is _CLAIMS


async def test_a_session_that_does_not_exist_is_not_alive() -> None:
    assert await _liveness(None).require_alive(_CLAIMS) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_a_revoked_session_is_not_alive() -> None:
    row = _row(revoked_at=_NOW - timedelta(seconds=1))

    assert await _liveness(row).require_alive(_CLAIMS) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_a_session_is_not_alive_at_its_expiry_instant() -> None:
    row = _row(expires_at=_NOW)

    assert await _liveness(row).require_alive(_CLAIMS) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_a_session_one_second_before_expiry_is_alive() -> None:
    row = _row(expires_at=_NOW + timedelta(seconds=1))

    assert await _liveness(row).require_alive(_CLAIMS) is _CLAIMS


@pytest.mark.parametrize("status", ["disabled", "deleted", "pending"])
async def test_an_account_that_is_not_active_cuts_the_session(status: str) -> None:
    row = _row(status=status)

    assert await _liveness(row).require_alive(_CLAIMS) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_a_session_owned_by_another_user_is_not_alive_for_this_ticket() -> None:
    row = _row(user_id=UUID("33333333-3333-3333-3333-333333333333"))

    assert await _liveness(row).require_alive(_CLAIMS) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_a_database_failure_is_not_reported_as_a_dead_session() -> None:
    liveness = _liveness(None, OperationalError("SELECT 1", {}, OSError("sin red")))

    with pytest.raises(DatabaseUnavailableError):
        await liveness.require_alive(_CLAIMS)


async def test_an_os_error_is_not_reported_as_a_dead_session() -> None:
    with pytest.raises(DatabaseUnavailableError):
        await _liveness(None, ConnectionRefusedError()).require_alive(_CLAIMS)
