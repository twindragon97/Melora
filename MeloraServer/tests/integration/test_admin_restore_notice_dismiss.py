"""Descarte auditado del aviso de frescura no probada con la aplicacion real y la base real.

Lo que las unitarias no dan: aqui el apunte de auditoria se escribe de verdad en `audit_event` y el marcador es un
fichero real en el volumen de instancia (redirigido a un temporal por `tests/conftest.py`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.restore_notice_marker import RESTORE_NOTICE_MARKER_NAME, raise_restore_notice
from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings, security_journal_directory
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_DISMISS_PATH = "/api/v1/admin/backups/restore-notice/dismiss"
_STATUS_PATH = "/api/v1/admin/status/backup"
_ACTION = "backup.restore_notice.dismissed"
_USERNAME_PREFIX = "rnotice-"
_SESSION_DEVICE = "rnotice-test"
_RAISED_AT = datetime(2026, 12, 1, 10, 30, 0, tzinfo=UTC)
_BACKUP_MARK = datetime(2026, 11, 30, 3, 0, 0, tzinfo=UTC)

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
_DISMISSAL_ROWS_SQL = (
    "SELECT actor_user_id, change_summary FROM audit_event WHERE action = :action ORDER BY occurred_at"
)


async def _owner_run(
    settings: Settings, sql: Any, params: dict[str, Any] | None = None, *, fetch: bool = False
) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                result = await connection.execute(text(sql) if isinstance(sql, str) else sql, params or {})
                return [dict(row) for row in result.mappings()] if fetch else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    # Los apuntes de auditoria referencian al usuario (FK): hay que vaciarlos para poder borrar al Owner de
    # prueba, que si se queda hace fallar a las pruebas que insertan el unico Owner.
    await _owner_run(settings, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_run(settings, "DELETE FROM session WHERE device_name = :device", {"device": _SESSION_DEVICE})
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
        existing = await _owner_run(settings, "SELECT id FROM app_user WHERE role = 'owner'", fetch=True)
    if existing:
        user_id = existing[0]["id"]
    else:
        user_id = uuid.uuid4()
        username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
        await _owner_run(
            settings,
            _INSERT_USER_SQL,
            {"id": user_id, "username": username, "email": f"{username}@example.test", "role": role.value},
        )
    token = generate_access_token()
    await _owner_run(
        settings,
        _INSERT_SESSION_SQL,
        {"id": uuid.uuid4(), "user_id": user_id, "access_token_hash": hash_access_token(token)},
    )
    return _Account(user_id=user_id, token=token)


async def _request(settings: Settings, method: str, path: str, account: _Account) -> httpx.Response:
    app = create_app(settings=settings, media_root=Path(settings.backup_dir).parent)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers=account.headers)
    finally:
        await app.state.login_service.aclose()


def _volume(settings: Settings, tmp_path: Path) -> Path:
    Path(settings.backup_dir).mkdir(parents=True, exist_ok=True)
    volume = security_journal_directory()
    assert tmp_path in volume.parents, "el volumen de instancia debe estar redirigido a un temporal"
    volume.mkdir(parents=True, exist_ok=True)
    return volume


async def _dismissals(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(settings, _DISMISSAL_ROWS_SQL, {"action": _ACTION}, fetch=True)


async def test_el_owner_descarta_el_aviso_y_queda_un_apunte_con_sus_fechas(
    test_db_env: Settings, tmp_path: Path
) -> None:
    volume = _volume(test_db_env, tmp_path)
    raise_restore_notice(volume, _RAISED_AT, _BACKUP_MARK)
    owner =await _account(test_db_env, Role.OWNER)
    rows_before = await _dismissals(test_db_env)

    response = await _request(test_db_env, "POST", _DISMISS_PATH, owner)

    assert response.status_code == 204
    new_rows = (await _dismissals(test_db_env))[len(rows_before) :]
    assert len(new_rows) == 1
    assert new_rows[0]["actor_user_id"] == owner.user_id
    summary = str(new_rows[0]["change_summary"])
    assert "raised_at" in summary
    assert "backup_mark" in summary
    assert not (volume / RESTORE_NOTICE_MARKER_NAME).exists()
    status = await _request(test_db_env, "GET", _STATUS_PATH, owner)
    assert status.status_code == 200
    assert status.json()["restore_notice"] == {"state": "none"}


async def test_sin_aviso_el_descarte_es_204_y_no_apunta_nada(test_db_env: Settings, tmp_path: Path) -> None:
    _volume(test_db_env, tmp_path)
    owner = await _account(test_db_env, Role.OWNER)
    rows_before = await _dismissals(test_db_env)

    response = await _request(test_db_env, "POST", _DISMISS_PATH, owner)

    assert response.status_code == 204
    assert len(await _dismissals(test_db_env)) == len(rows_before)


async def test_un_admin_no_puede_descartar_y_el_aviso_sigue(test_db_env: Settings, tmp_path: Path) -> None:
    volume = _volume(test_db_env, tmp_path)
    raise_restore_notice(volume, _RAISED_AT, _BACKUP_MARK)
    admin = await _account(test_db_env, Role.ADMIN)
    rows_before = await _dismissals(test_db_env)

    response = await _request(test_db_env, "POST", _DISMISS_PATH, admin)

    assert response.status_code == 403
    assert (volume / RESTORE_NOTICE_MARKER_NAME).is_file()
    assert len(await _dismissals(test_db_env)) == len(rows_before)


async def test_el_estado_de_copia_trae_el_aviso_levantado_con_sus_fechas(
    test_db_env: Settings, tmp_path: Path
) -> None:
    volume = _volume(test_db_env, tmp_path)
    raise_restore_notice(volume, _RAISED_AT, _BACKUP_MARK)
    admin = await _account(test_db_env, Role.ADMIN)

    response = await _request(test_db_env, "GET", _STATUS_PATH, admin)

    assert response.status_code == 200
    notice = response.json()["restore_notice"]
    assert notice["state"] == "raised"
    assert datetime.fromisoformat(notice["raised_at"]) == _RAISED_AT
    assert datetime.fromisoformat(notice["backup_mark"]) == _BACKUP_MARK
