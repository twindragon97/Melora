"""M24a-2 fix C: `auth.account_disabled` distinto de `auth.session_revoked`.

Motores falsos: la decisión del código vive en la lógica de dominio, no en SQL.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from melora.identity.refresh import RefreshRejected, RefreshService
from melora.identity.session_validation import (
    ACCOUNT_DISABLED,
    SESSION_REVOKED,
    TOKEN_INVALID,
    SessionRejected,
    SessionValidator,
)
from melora.platform.config import RefreshTokenSettings

_NOW = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
_LATER = _NOW + timedelta(hours=1)


class _Result:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self._row = row

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row


class _Connection:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def execute(self, sql: Any, params: Any = None) -> _Result:
        return _Result(self._handler(str(sql)))

    def begin(self) -> Any:
        @asynccontextmanager
        async def _transaction() -> Any:
            yield

        return _transaction()


class _Engine:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def connect(self) -> Any:
        @asynccontextmanager
        async def _connection() -> Any:
            yield _Connection(self._handler)

        return _connection()


def _validator(row: dict[str, Any] | None) -> SessionValidator:
    return SessionValidator(
        engine=_Engine(lambda sql: row),  # type: ignore[arg-type]
        last_seen_throttle_seconds=60,
        clock=lambda: _NOW,
    )


def _session_row(*, status: str = "active", revoked: bool = False) -> dict[str, Any]:
    return {
        "session_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "access_token_expires_at": _LATER,
        "revoked_at": _NOW if revoked else None,
        "expires_at": _LATER,
        "remember_device": False,
        "reauth_at": None,
        "role": "user",
        "status": status,
    }


async def test_cuenta_desactivada_con_sesion_viva_da_account_disabled() -> None:
    result = await _validator(_session_row(status="disabled")).validate("t")
    assert result == SessionRejected(ACCOUNT_DISABLED)


async def test_cuenta_desactivada_con_sesion_ya_revocada_gana_account_disabled() -> None:
    result = await _validator(_session_row(status="disabled", revoked=True)).validate("t")
    assert result == SessionRejected(ACCOUNT_DISABLED)


async def test_sesion_revocada_de_cuenta_activa_sigue_siendo_session_revoked() -> None:
    result = await _validator(_session_row(revoked=True)).validate("t")
    assert result == SessionRejected(SESSION_REVOKED)


async def test_token_desconocido_no_revela_nada_de_la_cuenta() -> None:
    result = await _validator(None).validate("falso")
    assert result == SessionRejected(TOKEN_INVALID)


# -- refresh ---------------------------------------------------------------


def _refresh_service(handler: Any) -> RefreshService:
    return RefreshService(
        engine=_Engine(handler),  # type: ignore[arg-type]
        access_token_ttl_seconds=900,
        refresh_token_settings=RefreshTokenSettings(
            grace_seconds=10, remembered_ttl_days=30, session_ttl_hours=12
        ),
        clock=lambda: _NOW,
    )


def _refresh_session_row(*, status: str, revoked: bool) -> dict[str, Any]:
    return {
        "user_id": uuid.uuid4(),
        "revoked_at": _NOW if revoked else None,
        "session_expires_at": _LATER,
        "absolute_expires_at": _LATER,
        "remember_device": False,
        "account_status": status,
        "account_role": "user",
        "account_display_name": "x",
    }


def _handler(
    *, active_hit: bool, token_status: str, status: str, revoked: bool, known: bool = True
) -> Any:
    session_id = uuid.uuid4()

    def handle(sql: str) -> dict[str, Any] | None:
        if sql.startswith("UPDATE refresh_token SET status = 'rotated'") and "token_hash" in sql:
            if not active_hit:
                return None
            return {"id": uuid.uuid4(), "session_id": session_id, "expires_at": _LATER}
        if "FROM refresh_token WHERE token_hash" in sql:
            if not known:
                return None
            return {
                "id": uuid.uuid4(),
                "session_id": session_id,
                "status": token_status,
                "used_at": _NOW - timedelta(days=1),
                "expires_at": _LATER,
                "revoke_reason": None,
            }
        if "FROM session s JOIN app_user" in sql:
            return _refresh_session_row(status=status, revoked=revoked)
        return None

    return handle


def _token() -> str:
    return "tok"


async def test_refresh_activo_de_cuenta_desactivada_da_account_disabled() -> None:
    service = _refresh_service(
        _handler(active_hit=True, token_status="active", status="disabled", revoked=True)
    )
    assert await service.rotate(_token()) == RefreshRejected(ACCOUNT_DISABLED)


async def test_refresh_ya_rotado_de_cuenta_desactivada_da_account_disabled() -> None:
    service = _refresh_service(
        _handler(active_hit=False, token_status="rotated", status="disabled", revoked=True)
    )
    assert await service.rotate(_token()) == RefreshRejected(ACCOUNT_DISABLED)


async def test_refresh_con_sesion_revocada_de_cuenta_activa_sigue_siendo_session_revoked() -> None:
    service = _refresh_service(
        _handler(active_hit=False, token_status="rotated", status="active", revoked=True)
    )
    assert await service.rotate(_token()) == RefreshRejected(SESSION_REVOKED)


async def test_refresh_token_desconocido_no_revela_la_cuenta() -> None:
    service = _refresh_service(
        _handler(
            active_hit=False, token_status="x", status="disabled", revoked=True, known=False
        )
    )
    result = await service.rotate(_token())
    assert result == RefreshRejected("auth.refresh_token_invalid")
