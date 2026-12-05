"""Aviso de frescura no probada por HTTP: lectura en `GET /api/v1/admin/status/backup` y descarte del Owner."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.audit.entry import ActorKind, AuditAction, AuditActor, AuditOutcome
from melora.backup.restore_notice_marker import RESTORE_NOTICE_MARKER_NAME, raise_restore_notice
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import admin_backup
from melora.interfaces.http.routes.admin_backup import (
    RESTORE_NOTICE_UNREMOVABLE_CODE,
    RESTORE_NOTICE_UNVERIFIABLE_CODE,
    build_admin_backup_router,
    build_backup_status_reader,
)
from melora.platform.errors import DatabaseUnavailableError
from tests.unit.test_admin_backup_start_route import _FakeEngine

DISMISS_PATH = "/api/v1/admin/backups/restore-notice/dismiss"
STATUS_PATH = "/api/v1/admin/status/backup"
NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
RAISED_AT = datetime(2026, 12, 4, 9, 30, 0, tzinfo=UTC)
BACKUP_MARK = datetime(2026, 12, 3, 2, 0, 0, tzinfo=UTC)
USER_ID, SESSION_ID = uuid.UUID(int=1), uuid.UUID(int=7)


class _Dismissals:
    """Doble del apunte: recuerda cada llamada y, si `error`, lanza sin apuntar."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[uuid.UUID, uuid.UUID, datetime, datetime | None]] = []
        self.error = error

    async def __call__(
        self, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID, raised_at: datetime, backup_mark: datetime | None
    ) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append((actor_user_id, actor_session_id, raised_at, backup_mark))


async def _permissions(role: Role) -> EffectivePermissions:
    return EffectivePermissions(permissions=ROLE_PACKAGES[role], version=1)


async def _read_status() -> dict:
    return {}


def _app(directory: Path, dismissals: _Dismissals, role: Role = Role.OWNER) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_backup_router(
            _read_status,
            restore_notice_directory=directory,
            audit_restore_notice_dismissal=dismissals,
        )
    )
    app.state.permission_store = SimpleNamespace(load=lambda *_a: _permissions(role))
    session = AuthenticatedSession(
        user_id=USER_ID,
        session_id=SESSION_ID,
        role=role.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _post(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.post(DISMISS_PATH)


def _marker(directory: Path) -> Path:
    return directory / RESTORE_NOTICE_MARKER_NAME


async def _status_body(directory: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    async def fake_mirror(_engine):
        return SimpleNamespace(instance_id="instance-1")

    async def fake_lock(_engine) -> bool:
        return False

    monkeypatch.setattr(admin_backup, "read_mirror_state", fake_mirror)
    monkeypatch.setattr(admin_backup, "backup_pass_lock_is_held", fake_lock)
    settings = SimpleNamespace(
        backup_dir=str(tmp_path / "backups"),
        db_backup=SimpleNamespace(password=None),
        nightly_backup_enabled=False,
        backup_timezone=UTC,
    )
    (tmp_path / "backups" / "instance-1").mkdir(parents=True)
    return await build_backup_status_reader(None, settings, directory)()  # type: ignore[arg-type]


async def test_la_lectura_trae_el_aviso_levantado_con_sus_fechas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, BACKUP_MARK)

    body = await _status_body(tmp_path, tmp_path, monkeypatch)

    assert body["restore_notice"] == {
        "state": "raised",
        "raised_at": RAISED_AT.isoformat(),
        "backup_mark": BACKUP_MARK.isoformat(),
    }


async def test_la_lectura_trae_backup_mark_null_si_la_copia_no_lo_declaraba(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, None)

    body = await _status_body(tmp_path, tmp_path, monkeypatch)

    assert body["restore_notice"] == {"state": "raised", "raised_at": RAISED_AT.isoformat(), "backup_mark": None}


async def test_la_lectura_sin_aviso_dice_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body = await _status_body(tmp_path, tmp_path, monkeypatch)

    assert body["restore_notice"] == {"state": "none"}


async def test_la_lectura_de_un_aviso_ilegible_dice_unverifiable_y_no_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _marker(tmp_path).write_text("no es json", encoding="utf-8")

    body = await _status_body(tmp_path, tmp_path, monkeypatch)

    assert body["restore_notice"] == {"state": "unverifiable"}


async def test_el_owner_descarta_el_aviso_con_apunte_y_el_fichero_se_retira(tmp_path: Path) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, BACKUP_MARK)
    dismissals = _Dismissals()

    response = await _post(_app(tmp_path, dismissals))

    assert response.status_code == 204
    assert response.content == b""
    assert dismissals.calls == [(USER_ID, SESSION_ID, RAISED_AT, BACKUP_MARK)]
    assert not _marker(tmp_path).exists()


async def test_sin_aviso_es_204_sin_apunte(tmp_path: Path) -> None:
    dismissals = _Dismissals()

    response = await _post(_app(tmp_path, dismissals))

    assert response.status_code == 204
    assert dismissals.calls == []


async def test_un_admin_recibe_403_y_el_aviso_sigue(tmp_path: Path) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, None)
    dismissals = _Dismissals()

    response = await _post(_app(tmp_path, dismissals, role=Role.ADMIN))

    assert response.status_code == 403
    assert dismissals.calls == []
    assert _marker(tmp_path).exists()


async def test_si_el_apunte_falla_es_503_unavailable_y_el_aviso_sigue(tmp_path: Path) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, None)
    dismissals = _Dismissals(error=DatabaseUnavailableError("sin base"))

    response = await _post(_app(tmp_path, dismissals))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert _marker(tmp_path).exists()


async def test_si_el_borrado_falla_tras_apuntar_es_503_unremovable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raise_restore_notice(tmp_path, RAISED_AT, None)
    dismissals = _Dismissals()

    def refuse(_directory: Path) -> bool:
        raise PermissionError("solo lectura")

    monkeypatch.setattr(admin_backup, "withdraw_restore_notice", refuse)

    response = await _post(_app(tmp_path, dismissals))

    assert response.status_code == 503
    assert response.json()["code"] == RESTORE_NOTICE_UNREMOVABLE_CODE == "backup.restore_notice_unremovable"
    assert len(dismissals.calls) == 1
    assert _marker(tmp_path).exists()
    assert str(tmp_path) not in response.text


async def test_un_aviso_ilegible_es_503_unverifiable_sin_apunte_y_sin_borrar(tmp_path: Path) -> None:
    _marker(tmp_path).write_text("no es json", encoding="utf-8")
    dismissals = _Dismissals()

    response = await _post(_app(tmp_path, dismissals))

    assert response.status_code == 503
    assert response.json()["code"] == RESTORE_NOTICE_UNVERIFIABLE_CODE
    assert dismissals.calls == []
    assert _marker(tmp_path).exists()


def test_el_directorio_y_el_apunte_van_juntos(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        build_admin_backup_router(_read_status, restore_notice_directory=tmp_path)
    with pytest.raises(ValueError):
        build_admin_backup_router(_read_status, audit_restore_notice_dismissal=_Dismissals())


async def test_el_auditor_real_escribe_el_apunte_con_actor_y_solo_instantes(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.interfaces.http import app as app_module

    recorded: list = []

    async def fake_load_actor(_connection, *, user_id, session_id):
        return AuditActor.user(user_id=user_id, display_name="Owner", role=Role.OWNER, session_id=session_id)

    async def fake_record(_connection, entry) -> None:
        recorded.append(entry)

    monkeypatch.setattr(app_module, "load_audit_actor", fake_load_actor)
    monkeypatch.setattr(app_module, "record", fake_record)

    await app_module.build_restore_notice_dismissal_auditor(_FakeEngine())(
        USER_ID, SESSION_ID, RAISED_AT, BACKUP_MARK
    )

    (entry,) = recorded
    assert entry.action is AuditAction.BACKUP_RESTORE_NOTICE_DISMISSED
    assert entry.action.value == "backup.restore_notice.dismissed"
    assert entry.outcome is AuditOutcome.SUCCEEDED
    assert entry.actor.kind is ActorKind.USER
    assert (entry.actor.user_id, entry.actor.session_id) == (USER_ID, SESSION_ID)
    assert entry.change_summary.as_json() == {
        "raised_at": RAISED_AT.isoformat(),
        "backup_mark": BACKUP_MARK.isoformat(),
    }
    assert entry.resource is None and entry.target_user is None


async def test_el_auditor_real_omite_backup_mark_si_no_existe_y_traduce_el_fallo_de_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import OperationalError

    from melora.audit.entry import ChangeSummary
    from melora.interfaces.http import app as app_module

    assert ChangeSummary.restore_notice_dismissed(RAISED_AT, None).as_json() == {"raised_at": RAISED_AT.isoformat()}

    cause = OperationalError("SELECT 1", {}, Exception("caida"))
    auditor = app_module.build_restore_notice_dismissal_auditor(_FakeEngine(error=cause))

    with pytest.raises(DatabaseUnavailableError) as raised:
        await auditor(USER_ID, SESSION_ID, RAISED_AT, None)

    assert raised.value.__cause__ is cause
