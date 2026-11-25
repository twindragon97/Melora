"""`POST /api/v1/admin/backups` (M25 P7): `run_backup_pass` doblado, nunca se hace una copia real."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from pathlib import Path

import pytest

from melora.backup.retention import BackupRootMissingError
from melora.interfaces.http.routes.admin_backup import (
    INTERVAL_UNVERIFIABLE_CODE,
    MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS,
    TOO_RECENT_CODE,
    ManualBackupRunner,
    _newest_good_backup_instant,
    build_admin_backup_router,
)
from melora.platform.errors import DatabaseUnavailableError

PATH = "/api/v1/admin/backups"
NOW = datetime(2026, 11, 25, 12, 0, 0, tzinfo=UTC)
WINDOW = 0.05


class _Pass:
    """Doble de `run_backup_pass`: cuenta llamadas y, si `hold`, se queda vivo hasta que se libere."""

    def __init__(self, status: BackupPassStatus = BackupPassStatus.DONE, *, hold: bool = False) -> None:
        self.status = status
        self.hold = hold
        self.calls = 0
        self.release = asyncio.Event()
        self.cancelled = False

    async def __call__(self) -> BackupPassOutcome:
        self.calls += 1
        if self.hold:
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        return BackupPassOutcome(self.status)


async def _permissions(role: Role) -> EffectivePermissions:
    return EffectivePermissions(permissions=ROLE_PACKAGES[role], version=1)


async def _read_status() -> dict:
    return {}


async def _no_good_backup_yet() -> datetime | None:
    return None


class _Audit:
    """Doble del apunte de auditoria: recuerda `(actor_user_id, actor_session_id)` de cada llamada."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.error = error

    async def __call__(self, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append((actor_user_id, actor_session_id))


def _app(
    runner: ManualBackupRunner,
    role: Role = Role.ADMIN,
    *,
    last_good=_no_good_backup_yet,
    audit: _Audit | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_backup_router(
            _read_status, runner, read_last_good_backup_at=last_good, audit_request=audit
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


def _runner(run_pass: _Pass, *, configured: bool = True) -> ManualBackupRunner:
    return ManualBackupRunner(run_pass, configured=configured, gate_window_seconds=WINDOW)


async def _post(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.post(PATH)


async def test_202_cuando_la_pasada_sigue_viva_tras_las_compuertas() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)

    response = await _post(_app(runner))

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "started"
    assert body["started_at"] == runner.started_at is not None
    assert run_pass.calls == 1
    await runner.stop()


async def test_202_si_la_pasada_ya_termino_bien() -> None:
    response = await _post(_app(_runner(_Pass(BackupPassStatus.DONE))))

    assert response.status_code == 202


async def test_409_backup_busy_si_la_clave_esta_ocupada() -> None:
    response = await _post(_app(_runner(_Pass(BackupPassStatus.SKIPPED_LOCK_BUSY))))

    assert response.status_code == 409
    assert response.json()["code"] == "backup.busy"


async def test_409_restore_pending() -> None:
    response = await _post(_app(_runner(_Pass(BackupPassStatus.SKIPPED_RESTORE_PENDING))))

    assert response.status_code == 409
    assert response.json()["code"] == "backup.restore_pending"


async def test_presencia_indeterminable_no_dice_restauracion_en_curso_y_nombra_el_volumen() -> None:
    response = await asyncio.wait_for(
        _post(_app(_runner(_Pass(BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE)))), timeout=5
    )

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "backup.restore_unverifiable"
    assert body["code"] != "backup.restore_pending"
    assert "restauracion en curso" not in response.text
    assert "volumen" in body["detail"] and "permisos" in body["detail"]
    assert "/data/" not in response.text and "\\" not in response.text


async def test_tras_pulsar_el_campo_en_memoria_no_muestra_el_resultado_anterior() -> None:
    run_pass = _Pass(BackupPassStatus.DONE)
    runner = _runner(run_pass)
    app = _app(runner)
    await asyncio.wait_for(_post(app), timeout=5)
    previous = runner.last_result
    assert previous is not None and previous["status"] == "done"

    run_pass.hold = True
    response = await asyncio.wait_for(_post(app), timeout=5)

    assert response.status_code == 202
    current = runner.last_result
    assert current is not None
    assert current["status"] == "running"
    assert current["started_at"] == response.json()["started_at"]
    assert "finished_at" not in current
    run_pass.release.set()
    await asyncio.wait_for(asyncio.sleep(0.05), timeout=5)
    assert runner.last_result["status"] == "done"
    assert runner.last_result["started_at"] == response.json()["started_at"]


async def test_409_not_configured_sin_lanzar_la_pasada() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass, configured=False)))

    assert response.status_code == 409
    assert response.json()["code"] == "backup.not_configured"
    assert run_pass.calls == 0


async def test_sin_el_permiso_no_se_lanza_nada() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), role=Role.LISTENER))

    assert response.status_code == 403
    assert run_pass.calls == 0


async def test_dos_pulsaciones_seguidas_lanzan_una_sola_pasada() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)
    app = _app(runner)

    first = await _post(app)
    second = await _post(app)

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["code"] == "backup.busy"
    assert run_pass.calls == 1
    await runner.stop()


async def test_terminada_la_primera_se_puede_lanzar_otra() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)
    app = _app(runner)
    await _post(app)
    run_pass.release.set()
    await asyncio.sleep(0.01)

    assert (await _post(app)).status_code == 202
    assert run_pass.calls == 2


async def test_al_apagar_la_pasada_en_curso_se_cancela() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)
    await _post(_app(runner))

    await runner.stop()

    assert run_pass.cancelled is True


async def test_una_pasada_que_lanza_no_se_pierde_ni_tumba_la_ruta() -> None:
    async def boom() -> BackupPassOutcome:
        raise OSError("/data/instance/secreto")

    response = await _post(_app(ManualBackupRunner(boom, configured=True, gate_window_seconds=WINDOW)))

    assert response.status_code == 500
    assert response.json()["code"] == "backup.failed"
    assert "secreto" not in response.text


async def test_una_pasada_fallida_dentro_de_la_ventana_no_responde_202() -> None:
    response = await _post(_app(_runner(_Pass(BackupPassStatus.FAILED))))

    assert response.status_code == 500
    assert response.json()["code"] == "backup.failed"
    assert response.json()["code"] != "backup.busy"


async def test_el_fallo_no_ofrece_ni_rutas_ni_el_mensaje_de_la_excepcion() -> None:
    async def boom() -> BackupPassOutcome:
        raise OSError("/data/instance/secreto")

    text = (await _post(_app(ManualBackupRunner(boom, configured=True, gate_window_seconds=WINDOW)))).text

    assert "/data/" not in text and "\\" not in text


def _last_good_ago(age: timedelta):
    async def read() -> datetime:
        return datetime.now(UTC) - age

    return read


async def test_copia_buena_reciente_se_niega_con_su_code_y_el_plazo() -> None:
    run_pass = _Pass()
    audit = _Audit()

    response = await _post(_app(_runner(run_pass), last_good=_last_good_ago(timedelta(minutes=10)), audit=audit))

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == TOO_RECENT_CODE == "backup.too_recent"
    assert body["code"] not in ("backup.busy", "backup.restore_pending", "backup.not_configured")
    # Faltan ~50 min: el plazo viaja en segundos, como instante y en la cabecera estandar.
    assert 49 * 60 <= body["retry_after_s"] <= 50 * 60 + 1
    assert response.headers["retry-after"] == str(body["retry_after_s"])
    next_allowed = datetime.fromisoformat(body["next_allowed_at"])
    assert next_allowed > datetime.now(UTC) + timedelta(minutes=49)
    assert run_pass.calls == 0
    assert audit.calls == []  # una negativa no se audita


async def test_copia_buena_antigua_arranca() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)

    response = await _post(_app(runner, last_good=_last_good_ago(MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS + timedelta(minutes=1))))

    assert response.status_code == 202
    assert run_pass.calls == 1
    await runner.stop()


async def test_sin_ninguna_copia_arranca() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_good=_no_good_backup_yet))

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_una_copia_con_fecha_futura_no_bloquea_mas_de_un_intervalo() -> None:
    response = await _post(_app(_runner(_Pass()), last_good=_last_good_ago(-timedelta(days=3650))))

    assert response.status_code == 409
    assert response.json()["retry_after_s"] <= MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS.total_seconds()


@pytest.mark.parametrize("error", [PermissionError("/data/backups/secreto"), BackupRootMissingError("/data/x")])
async def test_directorio_ilegible_no_abre_la_puerta(error: OSError) -> None:
    run_pass = _Pass()
    audit = _Audit()

    async def unreadable() -> datetime | None:
        raise error

    response = await _post(_app(_runner(run_pass), last_good=unreadable, audit=audit))

    assert response.status_code == 503
    assert response.json()["code"] == INTERVAL_UNVERIFIABLE_CODE == "backup.interval_unverifiable"
    assert "secreto" not in response.text and "/data/" not in response.text
    assert run_pass.calls == 0
    assert audit.calls == []


def test_raiz_presente_sin_directorio_de_instancia_no_hay_copias_y_raiz_ausente_lanza(tmp_path: Path) -> None:
    now = datetime.now(UTC)

    assert _newest_good_backup_instant(tmp_path / "instancia", now) is None
    with pytest.raises(BackupRootMissingError):
        _newest_good_backup_instant(tmp_path / "no_existe" / "instancia", now)


async def test_la_pulsacion_aceptada_se_audita_con_el_actor() -> None:
    audit = _Audit()
    runner = _runner(_Pass(hold=True))

    response = await _post(_app(runner, audit=audit))

    assert response.status_code == 202
    assert audit.calls == [(uuid.UUID(int=1), uuid.UUID(int=7))]
    await runner.stop()


async def test_una_negativa_en_memoria_no_se_audita() -> None:
    audit = _Audit()

    await _post(_app(_runner(_Pass(), configured=False), audit=audit))

    assert audit.calls == []


async def test_si_el_apunte_no_se_puede_escribir_la_pasada_no_arranca() -> None:
    run_pass = _Pass()
    audit = _Audit(error=DatabaseUnavailableError("sin base"))

    response = await _post(_app(_runner(run_pass), audit=audit))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert run_pass.calls == 0


class _FakeConnection:
    """Conexion doble: `begin()` y `connect()` son gestores de contexto vacios."""

    def begin(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc) -> None:
        return None


class _FakeEngine:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def connect(self):
        if self.error is not None:
            raise self.error
        return _FakeConnection()


async def test_el_auditor_real_escribe_el_apunte_con_el_actor_y_sin_datos_del_usuario(monkeypatch) -> None:
    from melora.audit.entry import ActorKind, AuditAction, AuditActor, AuditOutcome
    from melora.interfaces.http import app as app_module

    user_id, session_id = uuid.UUID(int=1), uuid.UUID(int=7)
    recorded: list = []

    async def fake_load_actor(_connection, *, user_id, session_id):
        return AuditActor.user(
            user_id=user_id, display_name="Admin", role=Role.ADMIN, session_id=session_id
        )

    async def fake_record(_connection, entry) -> None:
        recorded.append(entry)

    monkeypatch.setattr(app_module, "load_audit_actor", fake_load_actor)
    monkeypatch.setattr(app_module, "record", fake_record)

    await app_module.build_backup_request_auditor(_FakeEngine())(user_id, session_id)

    (entry,) = recorded
    assert entry.action is AuditAction.BACKUP_MANUAL_REQUESTED
    assert entry.outcome is AuditOutcome.SUCCEEDED
    assert entry.actor.kind is ActorKind.USER
    assert (entry.actor.user_id, entry.actor.session_id) == (user_id, session_id)
    assert entry.change_summary.as_json() == {}
    assert entry.resource is None and entry.target_user is None and entry.reason is None


async def test_el_auditor_real_traduce_el_fallo_de_base_y_conserva_la_causa() -> None:
    from sqlalchemy.exc import OperationalError

    from melora.interfaces.http import app as app_module

    cause = OperationalError("SELECT 1", {}, Exception("caida"))
    auditor = app_module.build_backup_request_auditor(_FakeEngine(error=cause))

    with pytest.raises(DatabaseUnavailableError) as raised:
        await auditor(uuid.UUID(int=1), uuid.UUID(int=7))

    assert raised.value.__cause__ is cause


def test_create_app_conecta_el_auditor_real_en_la_ruta_de_la_copia_manual() -> None:
    """`create_app()` necesita ajustes reales, asi que se lee `app.py` con `ast`: pasar `None` (o nada) deja
    D-397 sin cumplir y ninguna otra prueba lo veria."""
    import ast

    source = (Path(__file__).parents[2] / "src/melora/interfaces/http/app.py").read_text(encoding="utf-8")
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "build_admin_backup_router"
    ]

    assert len(calls) == 1
    audit_arguments = [kw.value for kw in calls[0].keywords if kw.arg == "audit_request"]
    assert len(audit_arguments) == 1
    wired = audit_arguments[0]
    assert isinstance(wired, ast.Call)
    assert isinstance(wired.func, ast.Name) and wired.func.id == "build_backup_request_auditor"


async def test_ninguna_ruta_absoluta_en_el_cuerpo_de_las_negativas() -> None:
    for status in (BackupPassStatus.SKIPPED_LOCK_BUSY, BackupPassStatus.SKIPPED_RESTORE_PENDING):
        text = (await _post(_app(_runner(_Pass(status))))).text
        assert "/data/" not in text and "\\" not in text
    text = (await _post(_app(_runner(_Pass(), configured=False)))).text
    assert "/data/" not in text and "\\" not in text
