"""D-105: `app_user.credential_state` marca y limpia, y el login lo devuelve sin restringir nada."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from melora.identity import (
    credential_reset_redeem,
    login,
    owner_break_glass,
    password_change,
)
from melora.interfaces.http.routes.auth import _login_success_body


def _sql(statement: object) -> str:
    return " ".join(str(statement).split())


def test_break_glass_marks_the_owner_must_change() -> None:
    assert "credential_state = 'must_change'" in _sql(owner_break_glass._UPDATE_PASSWORD_SQL)


@pytest.mark.parametrize(
    "module", [password_change, credential_reset_redeem], ids=["self_change", "reset_redeem"]
)
def test_every_password_change_path_clears_the_state(module: object) -> None:
    assert "credential_state = 'ok'" in _sql(module._UPDATE_PASSWORD_SQL)


def test_login_rehash_does_not_touch_the_state() -> None:
    # Un rehash no es un cambio de contraseña: no puede limpiar un must_change.
    assert "credential_state" not in _sql(login._UPDATE_PASSWORD_HASH_SQL)


def test_login_reads_the_state() -> None:
    assert "credential_state" in _sql(login._SELECT_USER_BY_USERNAME_SQL)


def _success(user: login.AuthenticatedUser) -> login.LoginSuccess:
    session = SimpleNamespace(
        access_token="a",
        expires_in=1,
        refresh_token="r",
        refresh_expires_in=2,
        session_id=uuid.UUID(int=7),
    )
    return login.LoginSuccess(user=user, session=session)  # type: ignore[arg-type]


def test_login_body_carries_the_state_inside_user_additively() -> None:
    user = login.AuthenticatedUser(
        id=uuid.UUID(int=1), username="o", display_name="O", credential_state="must_change"
    )
    body = _login_success_body(_success(user))
    assert body["user"]["credential_state"] == "must_change"  # type: ignore[index]
    # Lo que ya existía no cambia de sitio ni de nombre.
    assert {"access_token", "refresh_token", "session_id"} <= body.keys()
    assert {"id", "username", "display_name"} <= body["user"].keys()  # type: ignore[union-attr]


def test_a_normal_account_logs_in_as_ok() -> None:
    user = login.AuthenticatedUser(id=uuid.UUID(int=1), username="u", display_name="U")
    assert _login_success_body(_success(user))["user"]["credential_state"] == "ok"  # type: ignore[index]
