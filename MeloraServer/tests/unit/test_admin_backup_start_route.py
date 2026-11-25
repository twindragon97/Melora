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
from melora.interfaces.http.routes.admin_backup import ManualBackupRunner, build_admin_backup_router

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


def _app(runner: ManualBackupRunner, role: Role = Role.ADMIN) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_backup_router(_read_status, runner))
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


async def test_ninguna_ruta_absoluta_en_el_cuerpo_de_las_negativas() -> None:
    for status in (BackupPassStatus.SKIPPED_LOCK_BUSY, BackupPassStatus.SKIPPED_RESTORE_PENDING):
        text = (await _post(_app(_runner(_Pass(status))))).text
        assert "/data/" not in text and "\\" not in text
    text = (await _post(_app(_runner(_Pass(), configured=False)))).text
    assert "/data/" not in text and "\\" not in text
