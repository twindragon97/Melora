"""`POST /api/v1/auth/register` (M24a-3 S5b): traducción HTTP del servicio de registro, con dobles."""

from __future__ import annotations

import logging
import uuid

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.invitation_register import (
    InvitationInvalid,
    JournalUnavailableForRegister,
    PasswordPolicyRejected,
    RateLimited,
    Registered,
    UsernameInvalid,
    UsernameTaken,
)
from melora.identity.login import AuthenticatedUser, IssuedSession, LoginSuccess
from melora.identity.permissions import Role
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.auth import _login_success_body
from melora.interfaces.http.routes.auth_register import build_auth_register_router
from melora.platform.errors import DatabaseUnavailableError

USER_ID = uuid.UUID(int=7)
SECRET_PASSWORD = "contrasena-super-secreta-9137"
SECRET_CODE = "CODIGO-SECRETO-ABCD"


class _RegisterService:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls: list[dict] = []

    async def register(self, *, raw_code: str, username: str, password: str, client_key: str) -> object:
        self.calls.append(
            {"raw_code": raw_code, "username": username, "password": password, "client_key": client_key}
        )
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _LoginService:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.calls: list[tuple[uuid.UUID, object]] = []

    async def issue_session_for_new_user(self, user_id: uuid.UUID, credentials: object) -> LoginSuccess:
        self.calls.append((user_id, credentials))
        if self.fail is not None:
            raise self.fail
        return _success()


def _success() -> LoginSuccess:
    return LoginSuccess(
        user=AuthenticatedUser(id=USER_ID, username="nuevo", display_name="nuevo"),
        session=IssuedSession(
            session_id=uuid.UUID(int=55),
            access_token="acc",
            expires_in=900,
            refresh_token="ref",
            refresh_expires_in=3600,
        ),
    )


async def _post(
    outcome: object, *, login: _LoginService | None = None, **overrides: object
) -> tuple[httpx.Response, _RegisterService, _LoginService]:
    register = _RegisterService(outcome)
    login = login or _LoginService()
    app = FastAPI()
    app.include_router(build_auth_register_router(register, login))  # type: ignore[arg-type]
    install_error_handlers(app)
    body = {"code": SECRET_CODE, "username": "nuevo", "password": SECRET_PASSWORD, "remember_device": False}
    body.update(overrides)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        response = await client.post("/api/v1/auth/register", json=body)
    return response, register, login


def test_register_has_a_five_per_minute_ip_rule_in_the_middleware() -> None:
    """R1a: sin regla, N registros en paralelo calculan N Argon2 en el semáforo que comparte el login.

    `create_app()` necesita ajustes reales, así que se lee el módulo con `ast` (como los tests de arquitectura):
    la regla existe con 5/min y está en la tupla `rules=` de `RateLimitMiddleware`.
    """
    import ast
    from pathlib import Path

    from melora.interfaces.http import app as app_module

    tree = ast.parse(Path(app_module.__file__).read_text(encoding="utf-8"))
    rule = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_REGISTER_RATE_LIMIT" for target in node.targets)
    )
    keywords = {kw.arg: ast.literal_eval(kw.value) for kw in rule.keywords}
    assert keywords == {"method": "POST", "path": "/api/v1/auth/register", "limit_per_minute": 5}

    registered = [
        element.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and any(isinstance(arg, ast.Name) and arg.id == "RateLimitMiddleware" for arg in node.args)
        for kw in node.keywords
        if kw.arg == "rules"
        for element in kw.value.elts
        if isinstance(element, ast.Name)
    ]
    assert "_REGISTER_RATE_LIMIT" in registered


@pytest.mark.parametrize(
    ("outcome", "status", "code"),
    [
        (InvitationInvalid(), 400, "auth.invitation_invalid"),
        (UsernameInvalid("reason"), 400, "auth.username_invalid"),
        (UsernameTaken(), 409, "auth.username_taken"),
        (PasswordPolicyRejected("Demasiado corta."), 400, "auth.password_policy"),
        (JournalUnavailableForRegister(), 503, "journal.unavailable"),
    ],
)
async def test_each_outcome_maps_to_its_status_and_code(outcome: object, status: int, code: str) -> None:
    response, _, login = await _post(outcome)

    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert login.calls == []


async def test_rate_limited_is_429_with_retry_after_like_the_middleware() -> None:
    response, _, login = await _post(RateLimited(retry_after_seconds=1234))

    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert response.headers["retry-after"] == "1234"
    assert response.headers["cache-control"] == "no-store"
    assert login.calls == []


async def test_service_receives_the_client_key_of_the_rate_limit_middleware() -> None:
    _, register, _ = await _post(UsernameTaken())

    # El cliente de `httpx.ASGITransport` es 127.0.0.1 por defecto.
    assert register.calls[0]["client_key"] == "127.0.0.1"


async def test_password_policy_detail_is_the_service_reason() -> None:
    response, _, _ = await _post(PasswordPolicyRejected("Demasiado corta."))

    assert response.json()["detail"] == "Demasiado corta."


async def test_journal_unavailable_carries_retry_after() -> None:
    response, _, _ = await _post(JournalUnavailableForRegister())

    assert response.headers["retry-after"] == "5"


async def test_database_unavailable_is_503_like_login() -> None:
    response, _, _ = await _post(DatabaseUnavailableError("x"))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


async def test_database_unavailable_while_opening_the_session_is_503() -> None:
    registered = Registered(user_id=USER_ID, username="nuevo", role=Role.LISTENER)

    response, _, _ = await _post(registered, login=_LoginService(DatabaseUnavailableError("x")))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


async def test_success_returns_exactly_the_login_body_and_opens_the_session_with_the_device_data() -> None:
    registered = Registered(user_id=USER_ID, username="nuevo", role=Role.LISTENER)

    response, register, login = await _post(
        registered, remember_device=True, device_id="dev-1", device_name="Portatil", platform="windows"
    )

    assert response.status_code == 200
    assert response.json() == _login_success_body(_success())
    assert response.headers["cache-control"] == "no-store"
    [call] = register.calls
    assert {k: v for k, v in call.items() if k != "client_key"} == {
        "raw_code": SECRET_CODE,
        "username": "nuevo",
        "password": SECRET_PASSWORD,
    }
    [(user_id, credentials)] = login.calls
    assert user_id == USER_ID
    assert credentials.remember_device is True  # type: ignore[attr-defined]
    assert credentials.device_id == "dev-1"  # type: ignore[attr-defined]
    assert credentials.device_name == "Portatil"  # type: ignore[attr-defined]


async def test_extra_field_is_422() -> None:
    response, register, _ = await _post(UsernameTaken(), unexpected="x")

    assert response.status_code == 422
    assert register.calls == []


async def test_username_is_not_trimmed_before_reaching_the_service() -> None:
    _, register, _ = await _post(UsernameInvalid("espacio"), username="nuevo ")

    assert register.calls[0]["username"] == "nuevo "


async def test_nothing_secret_reaches_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    registered = Registered(user_id=USER_ID, username="nuevo", role=Role.LISTENER)

    for outcome in (registered, InvitationInvalid(), DatabaseUnavailableError("x")):
        await _post(outcome)

    assert SECRET_PASSWORD not in caplog.text
    assert SECRET_CODE not in caplog.text
