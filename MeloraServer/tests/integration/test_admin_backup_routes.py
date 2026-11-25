"""`GET /api/v1/admin/status/backup` y `POST /api/v1/admin/backups` con la aplicacion real (M25 P8, T1).

Lo que las unitarias no pueden dar: aqui el disco y la base NO estan falseados. El estado lee el directorio de copias
y el de instancia de verdad, y la base (`read_mirror_state`, `backup_pass_lock_is_held`) de verdad.

SEGURIDAD: una pasada de copia real escribe en el volumen del owner (ya paso dos veces). Por eso esta prueba
NUNCA ejercita el camino del 202: el `POST` se hace siempre SIN contrasena de copia, y `ManualBackupRunner`
se niega con `backup.not_configured` de forma sincrona, antes de crear tarea, tocar disco o auditar. Todo lo que se
escribe va en `tmp_path`; el volumen de instancia ya esta redirigido a un temporal por `tests/conftest.py`.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.database_dump import MANIFEST_INSTANT_FORMAT, TIMESTAMP_FORMAT
from melora.backup.manifest import (
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    write_manifest_atomically,
)
from melora.backup.nightly import NIGHTLY_HOUR
from melora.backup.retention import RETAINED_BACKUP_COUNT
from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings, security_journal_directory
from melora.platform.security_journal.startup import read_mirror_state
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_STATUS_PATH = "/api/v1/admin/status/backup"
_START_PATH = "/api/v1/admin/backups"
_USERNAME_PREFIX = "bkproute-"
_SESSION_DEVICE = "bkproute-test"
_EXPECTED_KEYS = {
    "state",
    "last_backup_at",
    "attempt_started_at",
    "retained_count",
    "retention_limit",
    "not_counted",
    "not_counted_total",
    "lastfm_purge_pending",
    "nightly_enabled",
    "nightly_run_hour",
    "nightly_timezone",
}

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
                result = await connection.execute(text(sql) if isinstance(sql, str) else sql, params or {})
                return [dict(row) for row in result.mappings()] if fetch else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(settings, "DELETE FROM session WHERE device_name = :device", {"device": _SESSION_DEVICE})
    await _owner_run(
        settings, "DELETE FROM app_user WHERE username LIKE :prefix", {"prefix": f"{_USERNAME_PREFIX}%"}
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


def _with_backup_password(settings: Settings, password: str | None) -> Settings:
    return dataclasses.replace(settings, db_backup=dataclasses.replace(settings.db_backup, password=password))


async def _request(
    settings: Settings, method: str, path: str, account: _Account | None
) -> httpx.Response:
    app = create_app(settings=settings, media_root=Path(settings.backup_dir).parent)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers=account.headers if account else None)
    finally:
        await app.state.login_service.aclose()


async def _instance_id(settings: Settings) -> str:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        return (await read_mirror_state(engine)).instance_id
    finally:
        await engine.dispose()


def _write_good_backup(instance_dir: Path, instance_id: str, started: datetime) -> Path:
    """Una copia que `scan_backups` cuenta como buena: nombre = inicio, manifiesto coherente y volcado del tamano dicho."""
    directory = instance_dir / started.strftime(TIMESTAMP_FORMAT)
    directory.mkdir(parents=True)
    dump = b"volcado de prueba"
    (directory / "database.dump").write_bytes(dump)
    write_manifest_atomically(
        directory,
        BackupManifest(
            instance_id=instance_id,
            started_at=started.strftime(MANIFEST_INSTANT_FORMAT),
            finished_at=(started + timedelta(seconds=5)).strftime(MANIFEST_INSTANT_FORMAT),
            database=DatabaseSection(
                file="database.dump",
                format="custom",
                sha256="0" * 64,
                bytes=len(dump),
                alembic_revision="head",
                journal_generation=1,
                pg_dump_version="16",
                server_version="16",
            ),
            keyring=KeyringSection(key_versions_required=(1,), digest_key_versions_required=(1,)),
        ),
    )
    return directory


def _tree(root: Path) -> set[str]:
    return {str(path.relative_to(root)) for path in root.rglob("*")}


def _whole_seconds(moment: datetime) -> datetime:
    return moment.replace(microsecond=0)


async def test_el_estado_lee_disco_y_base_reales_y_trae_las_once_claves(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, "contrasena-de-prueba")
    instance_id = await _instance_id(settings)
    instance_dir = Path(settings.backup_dir) / instance_id
    started = _whole_seconds(datetime.now(UTC)) - timedelta(hours=2)
    _write_good_backup(instance_dir, instance_id, started)
    admin = await _account(settings, Role.ADMIN)

    response = await _request(settings, "GET", _STATUS_PATH, admin)

    assert response.status_code == 200
    body = response.json()
    assert set(body) >= _EXPECTED_KEYS
    assert body["state"] == "ok"
    assert body["last_backup_at"] == started.isoformat()
    assert body["attempt_started_at"] is None
    assert body["retained_count"] == 1
    assert body["retention_limit"] == RETAINED_BACKUP_COUNT
    assert body["not_counted"] == []
    assert body["not_counted_total"] == 0
    assert body["lastfm_purge_pending"] is False
    assert body["nightly_enabled"] is False
    assert body["nightly_run_hour"] == NIGHTLY_HOUR
    assert body["nightly_timezone"] == "UTC"


async def test_sin_contrasena_de_copia_el_estado_es_not_configured(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, None)
    # La raiz de copias debe existir: `_read_disk` llama a `scan_backups` aunque no haya contrasena, y una raiz
    # ausente (volumen sin montar) es un 503 a proposito, no «no hay copias».
    Path(settings.backup_dir).mkdir(parents=True)
    admin = await _account(settings, Role.ADMIN)

    response = await _request(settings, "GET", _STATUS_PATH, admin)

    assert response.status_code == 200
    assert response.json()["state"] == "not_configured"


async def test_una_raiz_de_copias_ausente_es_503_y_no_un_estado_inventado(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, "contrasena-de-prueba")
    assert not Path(settings.backup_dir).exists()
    admin = await _account(settings, Role.ADMIN)

    response = await _request(settings, "GET", _STATUS_PATH, admin)

    assert response.status_code == 503
    assert response.json()["code"] == "backup_status_unavailable"
    assert "state" not in response.json()


async def test_un_directorio_con_nombre_de_copia_pero_sin_manifiesto_sale_en_not_counted(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, "contrasena-de-prueba")
    instance_id = await _instance_id(settings)
    instance_dir = Path(settings.backup_dir) / instance_id
    now = _whole_seconds(datetime.now(UTC))
    _write_good_backup(instance_dir, instance_id, now - timedelta(hours=2))
    without_manifest = instance_dir / (now - timedelta(hours=5)).strftime(TIMESTAMP_FORMAT)
    without_manifest.mkdir()
    without_dump = _write_good_backup(instance_dir, instance_id, now - timedelta(hours=4))
    (without_dump / "database.dump").unlink()
    admin = await _account(settings, Role.ADMIN)

    response = await _request(settings, "GET", _STATUS_PATH, admin)

    assert response.status_code == 200
    body = response.json()
    assert body["retained_count"] == 1
    assert body["not_counted_total"] == 2
    assert body["not_counted"] == [
        {"name": without_manifest.name, "reason": "manifest_unreadable"},
        {"name": without_dump.name, "reason": "dump_missing_or_wrong_size"},
    ]


async def test_un_listener_no_puede_leer_el_estado(test_db_env: Settings, tmp_path: Path) -> None:
    settings = _with_backup_password(test_db_env, "contrasena-de-prueba")
    listener = await _account(settings, Role.LISTENER)

    response = await _request(settings, "GET", _STATUS_PATH, listener)

    assert response.status_code == 403
    assert "retention_limit" not in response.text


async def test_sin_token_el_estado_es_401(test_db_env: Settings, tmp_path: Path) -> None:
    response = await _request(_with_backup_password(test_db_env, None), "GET", _STATUS_PATH, None)

    assert response.status_code == 401


async def test_el_post_sin_contrasena_se_niega_not_configured_y_no_escribe_nada(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, None)
    Path(settings.backup_dir).mkdir(parents=True, exist_ok=True)
    instance_volume = security_journal_directory()
    assert tmp_path in instance_volume.parents, "el volumen de instancia debe estar redirigido a un temporal"
    instance_volume.mkdir(parents=True, exist_ok=True)
    admin = await _account(settings, Role.ADMIN)
    audit_before = await _owner_run(settings, "SELECT count(*) AS n FROM audit_event", fetch=True)
    tree_before = _tree(tmp_path)

    response = await _request(settings, "POST", _START_PATH, admin)

    assert response.status_code == 409
    assert response.json()["code"] == "backup.not_configured"
    assert _tree(tmp_path) == tree_before
    assert not (instance_volume / "backup-attempt").exists()
    audit_after = await _owner_run(settings, "SELECT count(*) AS n FROM audit_event", fetch=True)
    assert audit_after == audit_before


async def test_un_listener_no_puede_pulsar_y_no_llega_a_la_negativa(
    test_db_env: Settings, tmp_path: Path
) -> None:
    settings = _with_backup_password(test_db_env, None)
    listener = await _account(settings, Role.LISTENER)

    response = await _request(settings, "POST", _START_PATH, listener)

    assert response.status_code == 403
    assert "backup.not_configured" not in response.text


async def test_sin_token_el_post_es_401(test_db_env: Settings, tmp_path: Path) -> None:
    response = await _request(_with_backup_password(test_db_env, None), "POST", _START_PATH, None)

    assert response.status_code == 401
