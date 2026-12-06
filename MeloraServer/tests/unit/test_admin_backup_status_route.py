"""`GET /api/v1/admin/status/backup` (M25 P7): contra `tmp_path`, sin base (engine y cerrojo sustituidos)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.failure_mark import write_attempt_mark
from melora.backup.nightly import NIGHTLY_HOUR, NightlyResultMemory
from melora.backup.retention import RETAINED_BACKUP_COUNT, UncountedBackup
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import admin_backup
from melora.interfaces.http.routes.admin_backup import (
    MAX_DISPLAY_NAME_LENGTH,
    ManualBackupRunner,
    build_admin_backup_router,
    build_backup_status_reader,
    display_name,
)
from melora.lastfm.purge_pending_marker import PURGE_PENDING_MARKER_NAME
from melora.platform.storage_access import set_backup_volume_warning
from tests.unit.test_backup_retention import _make_backup, _stamp

PATH = "/api/v1/admin/status/backup"
INSTANCE_ID = "inst-1"
NOW = datetime(2026, 11, 25, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def directories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """`(mark_directory, backups_directory)`: DISTINTOS, como en produccion."""
    mark_directory = tmp_path / "instance"
    backups_directory = tmp_path / "backups" / INSTANCE_ID
    mark_directory.mkdir()
    backups_directory.mkdir(parents=True)

    async def read_mirror_state(_engine: object) -> SimpleNamespace:
        return SimpleNamespace(instance_id=INSTANCE_ID)

    async def lock_is_held(_engine: object) -> bool:
        return False

    monkeypatch.setattr(admin_backup, "read_mirror_state", read_mirror_state)
    monkeypatch.setattr(admin_backup, "backup_pass_lock_is_held", lock_is_held)
    return mark_directory, backups_directory


def _settings(
    tmp_path: Path,
    *,
    password: str | None = "secreto",
    nightly_enabled: bool = False,
    timezone: tzinfo = UTC,
) -> SimpleNamespace:
    return SimpleNamespace(
        backup_dir=str(tmp_path / "backups"),
        db_backup=SimpleNamespace(password=password),
        nightly_backup_enabled=nightly_enabled,
        backup_timezone=timezone,
    )


async def _permissions(role: Role) -> EffectivePermissions:
    return EffectivePermissions(permissions=ROLE_PACKAGES[role], version=1)


async def _no_good_backup_yet() -> None:
    return None


async def _no_audit(_user_id: uuid.UUID, _session_id: uuid.UUID) -> None:
    return None


def _app(
    read_status,
    role: Role = Role.ADMIN,
    runner: ManualBackupRunner | None = None,
    nightly_memory: NightlyResultMemory | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_backup_router(
            read_status,
            runner,
            nightly_memory,
            read_last_good_backup_at=_no_good_backup_yet,
            read_last_attempt_at=_no_good_backup_yet,
            audit_request=_no_audit,
        )
    )
    app.state.permission_store = SimpleNamespace(load=lambda *_a: _permissions(role))
    session = AuthenticatedSession(
        user_id=uuid.UUID(int=1),
        session_id=uuid.UUID(int=7),
        role=role.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _get(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(PATH)


def _reader(tmp_path: Path, mark_directory: Path, **kw):
    return build_backup_status_reader(object(), _settings(tmp_path, **kw), mark_directory)


async def test_el_cuerpo_con_una_copia_buena_real_en_disco(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    mark_directory, backups_directory = directories
    _make_backup(backups_directory, _stamp(3))
    _make_backup(backups_directory, _stamp(9), valid=False)
    write_attempt_mark(mark_directory, now=datetime(2026, 11, 3, 2, 59, tzinfo=UTC))

    response = await _get(_app(_reader(tmp_path, mark_directory)))

    assert response.status_code == 200
    assert response.json() == {
        "state": "ok",
        "last_backup_at": "2026-11-03T03:00:00+00:00",
        "attempt_started_at": "2026-11-03T02:59:00+00:00",
        "retained_count": 1,
        "retention_limit": RETAINED_BACKUP_COUNT,
        "not_counted": [{"name": _stamp(9), "reason": "manifest_unreadable"}],
        "not_counted_total": 1,
        "lastfm_purge_pending": False,
        "restore_notice": {"state": "none"},
        "nightly_enabled": False,
        "nightly_run_hour": NIGHTLY_HOUR,
        "nightly_timezone": "UTC",
        "volume_warning": None,
    }


@pytest.fixture
def clean_volume_warning():
    set_backup_volume_warning(None)
    yield
    set_backup_volume_warning(None)


async def test_volume_warning_lleva_el_mensaje_del_arranque(
    tmp_path: Path, directories: tuple[Path, Path], clean_volume_warning: None
) -> None:
    mark_directory, _ = directories
    set_backup_volume_warning("No se puede escribir en /backups (Permission denied).")

    body = (await _get(_app(_reader(tmp_path, mark_directory)))).json()

    assert body["volume_warning"] == "No se puede escribir en /backups (Permission denied)."


async def test_volume_warning_es_null_sin_aviso(
    tmp_path: Path, directories: tuple[Path, Path], clean_volume_warning: None
) -> None:
    mark_directory, _ = directories

    body = (await _get(_app(_reader(tmp_path, mark_directory)))).json()

    assert "volume_warning" in body
    assert body["volume_warning"] is None


@pytest.mark.parametrize("enabled", [True, False])
async def test_nightly_enabled_refleja_el_ajuste(
    tmp_path: Path, directories: tuple[Path, Path], enabled: bool
) -> None:
    mark_directory, _ = directories

    body = (await _get(_app(_reader(tmp_path, mark_directory, nightly_enabled=enabled)))).json()

    assert body["nightly_enabled"] is enabled
    assert body["nightly_run_hour"] == 3


class _NamedZone(tzinfo):
    """Imita a `ZoneInfo` (lleva `key`) sin necesitar tzdata, que este entorno Windows no trae."""

    key = "Europe/Madrid"

    def utcoffset(self, _instant: datetime | None) -> timedelta:
        return timedelta(hours=1)

    def dst(self, _instant: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, _instant: datetime | None) -> str:
        return "CET"


@pytest.mark.parametrize(
    ("zone", "expected"),
    # Sin caso `None`: `Settings.backup_timezone` es `tzinfo` con `UTC` por omision, asi que fijar `None`
    # no probaria nada del sistema.
    [(_NamedZone(), "Europe/Madrid"), (UTC, "UTC")],
)
async def test_nightly_timezone_es_el_nombre_de_la_zona(
    tmp_path: Path, directories: tuple[Path, Path], zone: tzinfo, expected: str
) -> None:
    mark_directory, _ = directories

    body = (await _get(_app(_reader(tmp_path, mark_directory, timezone=zone)))).json()

    assert body["nightly_timezone"] == expected


async def test_sin_directorio_de_copias_es_never_run_y_no_un_fallo(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    mark_directory, backups_directory = directories
    backups_directory.rmdir()

    body = (await _get(_app(_reader(tmp_path, mark_directory)))).json()

    assert body["state"] == "never_run"
    assert body["last_backup_at"] is None
    assert body["retained_count"] == 0
    assert body["not_counted"] == []


async def test_sin_contrasena_de_copia_el_estado_es_not_configured(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    mark_directory, _ = directories

    body = (await _get(_app(_reader(tmp_path, mark_directory, password=None)))).json()

    assert body["state"] == "not_configured"


async def test_el_aviso_de_purgado_presente_ausente_e_indeterminable(
    tmp_path: Path, directories: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    mark_directory, _ = directories
    app = _app(_reader(tmp_path, mark_directory))

    assert (await _get(app)).json()["lastfm_purge_pending"] is False

    (mark_directory / PURGE_PENDING_MARKER_NAME).write_text("x", encoding="utf-8")
    assert (await _get(app)).json()["lastfm_purge_pending"] is True

    # Indeterminable: `null`, nunca `false`. La pantalla no puede afirmar «no hay aviso» cuando no se sabe.
    monkeypatch.setattr(admin_backup, "path_presence", lambda _path: None)
    assert (await _get(app)).json()["lastfm_purge_pending"] is None


async def test_un_fallo_al_leer_responde_503_con_retry_after_y_sin_el_mensaje() -> None:
    async def read_status() -> dict:
        raise OSError("/data/instance/secreto")

    response = await _get(_app(read_status))

    assert response.status_code == 503
    assert response.json()["code"] == "backup_status_unavailable"
    # Como su hermana del diario: `problem_response` lleva el reintento en el cuerpo (`retry_after_s`).
    assert response.json()["retry_after_s"] == 5
    assert "secreto" not in response.text


async def test_sin_el_permiso_no_se_lee_el_estado() -> None:
    called = False

    async def read_status() -> dict:
        nonlocal called
        called = True
        return {}

    response = await _get(_app(read_status, role=Role.LISTENER))

    assert response.status_code == 403
    assert called is False


async def test_ninguna_ruta_absoluta_en_el_cuerpo(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    mark_directory, backups_directory = directories
    _make_backup(backups_directory, _stamp(3))
    _make_backup(backups_directory, _stamp(9), valid=False)

    response = await _get(_app(_reader(tmp_path, mark_directory)))

    for fragment in (str(tmp_path), tmp_path.as_posix(), "/data/", INSTANCE_ID):
        assert fragment not in response.text


async def test_un_nombre_con_salto_de_linea_no_sale_crudo(
    tmp_path: Path, directories: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    mark_directory, _ = directories
    hostile = UncountedBackup(name="2026\nFALSO\x00‮" + "x" * 500, reason="manifest_unreadable")
    monkeypatch.setattr(admin_backup, "scan_backups", lambda _dir, _now: ([], [hostile]))
    (directories[1]).mkdir(exist_ok=True)

    response = await _get(_app(_reader(tmp_path, mark_directory)))

    shown = response.json()["not_counted"][0]["name"]
    assert "\n" not in shown and "\x00" not in shown and "‮" not in shown
    assert len(shown) <= MAX_DISPLAY_NAME_LENGTH + 3
    assert shown.startswith("2026\\nFALSO")


async def test_un_fallo_del_volcado_deja_la_marca_sin_copia_buena_y_el_estado_es_failed(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    mark_directory, backups_directory = directories
    write_attempt_mark(mark_directory, now=datetime.now(UTC) - timedelta(hours=2))

    body = (await _get(_app(_reader(tmp_path, mark_directory)))).json()

    assert body["state"] == "failed"
    assert body["retained_count"] == 0
    assert body["attempt_started_at"] is not None


class _FinishedPass:
    def __init__(self, outcome: BackupPassOutcome) -> None:
        self.outcome = outcome

    async def __call__(self) -> BackupPassOutcome:
        return self.outcome


async def _status_with_runner(tmp_path: Path, mark_directory: Path, runner: ManualBackupRunner) -> dict:
    return (await _get(_app(_reader(tmp_path, mark_directory), runner=runner))).json()


async def test_sin_pasada_manual_el_ultimo_resultado_en_memoria_es_null(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    runner = ManualBackupRunner(_FinishedPass(BackupPassOutcome(BackupPassStatus.DONE)), configured=True)

    body = await _status_with_runner(tmp_path, directories[0], runner)

    assert body["last_manual_result_in_memory"] is None


async def test_el_ultimo_resultado_expone_status_y_solo_la_clase_de_cada_error(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    outcome = BackupPassOutcome(
        BackupPassStatus.DONE,
        retention_error=PermissionError("/data/backups/secreto"),
        partial_sweep_error=OSError("/data/backups/otro"),
        attempt_mark_error=FileNotFoundError("/data/instance/marca"),
    )
    runner = ManualBackupRunner(_FinishedPass(outcome), configured=True, gate_window_seconds=0.05)
    await runner.start()

    body = await _status_with_runner(tmp_path, directories[0], runner)

    result = body["last_manual_result_in_memory"]
    assert result["status"] == "done"
    assert result["attempt_mark_error"] == "FileNotFoundError"
    assert result["retention_error"] == "PermissionError"
    assert result["partial_sweep_error"] == "OSError"
    assert result["error"] is None
    assert "secreto" not in str(body) and "/data/" not in str(body)


async def test_un_fallo_anterior_a_la_marca_llega_a_la_ruta_de_estado(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    runner = ManualBackupRunner(
        _FinishedPass(BackupPassOutcome(BackupPassStatus.FAILED, error=ConnectionError("/x/y"))),
        configured=True,
        gate_window_seconds=0.05,
    )
    await runner.start()

    body = await _status_with_runner(tmp_path, directories[0], runner)

    assert body["state"] == "never_run"  # el disco no vio nada: solo la memoria lo sabe
    assert body["last_manual_result_in_memory"]["status"] == "failed"
    assert body["last_manual_result_in_memory"]["error"] == "ConnectionError"


async def test_sin_vuelta_nocturna_el_campo_en_memoria_es_null(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    app = _app(_reader(tmp_path, directories[0]), nightly_memory=NightlyResultMemory())

    body = (await _get(app)).json()

    assert body["last_nightly_result_in_memory"] is None


async def test_un_fallo_nocturno_llega_a_la_ruta_con_solo_la_clase(
    tmp_path: Path, directories: tuple[Path, Path]
) -> None:
    memory = NightlyResultMemory()
    memory.record(
        BackupPassOutcome(
            BackupPassStatus.FAILED,
            error=ConnectionError("/data/secreto"),
            retention_error=PermissionError("/data/backups/otro"),
        ),
        NOW,
    )

    body = (await _get(_app(_reader(tmp_path, directories[0]), nightly_memory=memory))).json()

    result = body["last_nightly_result_in_memory"]
    assert body["state"] == "never_run"  # el disco no vio nada: solo la memoria lo sabe
    assert result["status"] == "failed"
    assert result["error"] == "ConnectionError"
    assert result["retention_error"] == "PermissionError"
    assert "secreto" not in str(body) and "/data/" not in str(body)


def test_display_name_deja_igual_un_nombre_normal() -> None:
    assert display_name("20261103T030000Z") == "20261103T030000Z"


async def test_los_directorios_que_no_cuentan_se_acotan_pero_el_total_es_completo(
    tmp_path: Path, directories: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    mark_directory, _ = directories
    many = [UncountedBackup(name=f"n{index}", reason="manifest_unreadable") for index in range(120)]
    monkeypatch.setattr(admin_backup, "scan_backups", lambda _dir, _now: ([], many))

    body = (await _get(_app(_reader(tmp_path, mark_directory)))).json()

    assert len(body["not_counted"]) == admin_backup.MAX_NOT_COUNTED_LISTED
    assert body["not_counted_total"] == 120
