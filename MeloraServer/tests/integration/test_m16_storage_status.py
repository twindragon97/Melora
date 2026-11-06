"""`GET /api/v1/admin/status/storage` con la aplicacion real y auth/roles reales (M16 T2).

Mismo andamiaje que `test_admin_audit_route.py`: cuentas insertadas con el rol
pedido y token sembrado en `session`. El `media_root` es un directorio temporal
para que los numeros sean los de un volumen real.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_PATH = "/api/v1/admin/status/storage"
_USERNAME_PREFIX = "storstat-"
_SESSION_DEVICE = "storstat-test"

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f":role, 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    f"'{_SESSION_DEVICE}', 'unknown', false, now(), now(), now() + interval '1 day', "
    "'2999-01-01T00:00:00Z')"
)


async def _owner_run(
    settings: Settings, sql: Any, params: dict[str, Any] | None = None, *, fetch: bool = False
) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                result = await connection.execute(
                    text(sql) if isinstance(sql, str) else sql, params or {}
                )
                return [dict(row) for row in result.mappings()] if fetch else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(
        settings, "DELETE FROM session WHERE device_name = :device", {"device": _SESSION_DEVICE}
    )
    await _owner_run(
        settings,
        "DELETE FROM app_user WHERE username LIKE :prefix",
        {"prefix": f"{_USERNAME_PREFIX}%"},
    )


@pytest.fixture(autouse=True)
async def _clean_accounts(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


@dataclass(frozen=True)
class _Account:
    user_id: uuid.UUID
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


async def _account(settings: Settings, role: Role) -> _Account:
    """El Owner es unico: si ya existe se le abre una sesion de prueba."""
    existing: list[dict[str, Any]] = []
    if role is Role.OWNER:
        existing = await _owner_run(
            settings, "SELECT id FROM app_user WHERE role = 'owner'", fetch=True
        )
    if existing:
        user_id = existing[0]["id"]
    else:
        user_id = uuid.uuid4()
        username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
        await _owner_run(
            settings,
            _INSERT_USER_SQL,
            {
                "id": user_id,
                "username": username,
                "email": f"{username}@example.test",
                "role": role.value,
            },
        )
    token = generate_access_token()
    await _owner_run(
        settings,
        _INSERT_SESSION_SQL,
        {"id": uuid.uuid4(), "user_id": user_id, "access_token_hash": hash_access_token(token)},
    )
    return _Account(user_id=user_id, token=token)


async def _get(
    settings: Settings, media_root: Path, account: _Account | None
) -> httpx.Response:
    app = create_app(settings=settings, media_root=media_root)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get(_PATH, headers=account.headers if account else None)
    finally:
        await app.state.login_service.aclose()


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OWNER])
async def test_admin_y_owner_reciben_numeros_reales_del_volumen(
    test_db_env: Settings, tmp_path: Path, role: Role
) -> None:
    account = await _account(test_db_env, role)

    response = await _get(test_db_env, tmp_path, account)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"free_bytes", "total_bytes", "measured_at"}
    assert isinstance(body["free_bytes"], int) and isinstance(body["total_bytes"], int)
    assert 0 < body["free_bytes"] <= body["total_bytes"]
    assert body["measured_at"].endswith("Z")


async def test_un_listener_es_403_sin_cifras(test_db_env: Settings, tmp_path: Path) -> None:
    listener = await _account(test_db_env, Role.LISTENER)

    response = await _get(test_db_env, tmp_path, listener)

    assert response.status_code == 403
    assert "free_bytes" not in response.text
    assert "total_bytes" not in response.text


async def test_sin_token_es_401(test_db_env: Settings, tmp_path: Path) -> None:
    response = await _get(test_db_env, tmp_path, None)

    assert response.status_code == 401
    assert "free_bytes" not in response.text


async def test_un_volumen_que_no_existe_es_503_storage_unavailable(
    test_db_env: Settings, tmp_path: Path
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)

    response = await _get(test_db_env, tmp_path / "no-existe", admin)

    assert response.status_code == 503
    assert response.json()["code"] == "storage_unavailable"
    assert "free_bytes" not in response.text


async def test_un_admin_degradado_a_listener_pierde_el_acceso_con_el_mismo_token(
    test_db_env: Settings, tmp_path: Path
) -> None:
    account = await _account(test_db_env, Role.ADMIN)
    assert (await _get(test_db_env, tmp_path, account)).status_code == 200

    await _owner_run(
        test_db_env,
        "UPDATE app_user SET role = 'listener' WHERE id = :id",
        {"id": account.user_id},
    )

    response = await _get(test_db_env, tmp_path, account)
    assert response.status_code == 403
