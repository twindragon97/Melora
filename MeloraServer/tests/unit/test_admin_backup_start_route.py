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

from melora.backup.failure_mark import (
    ATTEMPT_MARK_NAME,
    AttemptMarkIOError,
    GarbageAttemptMarkError,
    UnreadableAttemptMarkError,
    write_attempt_mark,
)
from melora.backup.retention import FUTURE_CLOCK_SLACK, BackupRootMissingError
from melora.interfaces.http.routes.admin_backup import (
    INTERVAL_UNVERIFIABLE_CODE,
    MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS,
    TOO_RECENT_CODE,
    ManualBackupRunner,
    _newest_good_backup_instant,
    build_admin_backup_router,
    build_last_attempt_reader,
    build_last_good_backup_reader,
)
from melora.platform.errors import DatabaseUnavailableError
from tests.unit.test_backup_retention import _make_backup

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
    last_attempt=_no_good_backup_yet,
    audit: _Audit | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_backup_router(
            _read_status,
            runner,
            read_last_good_backup_at=last_good,
            read_last_attempt_at=last_attempt,
            audit_request=_Audit() if audit is None else audit,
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


async def test_marca_del_intento_no_escribible_es_503_y_nombra_el_volumen_de_instancia() -> None:
    response = await asyncio.wait_for(
        _post(_app(_runner(_Pass(BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE)))), timeout=5
    )

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "backup.attempt_mark_unwritable"
    assert "volumen de instancia" in body["detail"]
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


async def test_fallo_persistente_el_intento_reciente_bloquea_aunque_no_haya_copia_buena() -> None:
    """Escenario de D-397: sin copia buena nueva (disco lleno) el intervalo sigue contando desde el INTENTO."""
    run_pass = _Pass()
    audit = _Audit()

    response = await _post(
        _app(_runner(run_pass), last_good=_no_good_backup_yet, last_attempt=_last_good_ago(timedelta(minutes=10)), audit=audit)
    )

    assert response.status_code == 409
    assert response.json()["code"] == TOO_RECENT_CODE
    assert run_pass.calls == 0
    assert audit.calls == []


async def test_intento_antiguo_y_sin_copia_buena_arranca() -> None:
    run_pass = _Pass()

    response = await _post(
        _app(_runner(run_pass), last_attempt=_last_good_ago(MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS + timedelta(minutes=1)))
    )

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_cuenta_el_mas_reciente_de_marca_y_copia_buena() -> None:
    """Marca perdida o vieja pero copia buena reciente: sigue bloqueando."""
    run_pass = _Pass()

    response = await _post(
        _app(
            _runner(run_pass),
            last_good=_last_good_ago(timedelta(minutes=5)),
            last_attempt=_last_good_ago(timedelta(hours=5)),
        )
    )

    assert response.status_code == 409
    assert run_pass.calls == 0


async def test_el_plazo_dice_la_verdad_con_una_referencia_levemente_futura() -> None:
    """Dentro de la tolerancia de reloj, el plazo es el real (mas de un intervalo) y no se recorta a uno."""
    response = await _post(_app(_runner(_Pass()), last_attempt=_last_good_ago(-timedelta(minutes=2))))

    assert response.status_code == 409
    body = response.json()
    assert body["retry_after_s"] > MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS.total_seconds()
    assert body["retry_after_s"] <= (MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS + timedelta(minutes=2)).total_seconds() + 1
    assert response.headers["retry-after"] == str(body["retry_after_s"])


class _MarkWritingPass(_Pass):
    """Doble de la pasada que, como la real, deja la marca del intento en `ahora` (sin tocar el disco)."""

    def __init__(self, mark: dict) -> None:
        super().__init__()
        self.mark = mark

    async def __call__(self) -> BackupPassOutcome:
        self.mark["at"] = datetime.now(UTC)
        return await super().__call__()


async def test_marca_futura_con_la_nocturna_apagada_la_primera_pulsacion_cura_y_la_segunda_da_el_plazo_real() -> None:
    mark = {"at": datetime.now(UTC) + timedelta(days=3650)}

    async def read_mark() -> datetime:
        return mark["at"]

    run_pass = _MarkWritingPass(mark)
    app = _app(_runner(run_pass), last_attempt=read_mark)

    first = await _post(app)
    second = await _post(app)

    assert first.status_code == 202
    assert run_pass.calls == 1
    assert second.status_code == 409
    assert second.json()["code"] == TOO_RECENT_CODE
    real_wait = MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS.total_seconds()
    assert real_wait - 60 <= second.json()["retry_after_s"] <= real_wait + 1


@pytest.mark.parametrize("reader", ["good", "attempt"])
async def test_una_sola_referencia_futura_se_descarta_y_la_pulsacion_se_acepta(reader: str) -> None:
    run_pass = _Pass()
    future = _last_good_ago(-timedelta(days=3650))
    kwargs = {"last_good": future} if reader == "good" else {"last_attempt": future}

    response = await _post(_app(_runner(run_pass), **kwargs))

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_las_dos_referencias_futuras_se_descartan_y_se_acepta() -> None:
    run_pass = _Pass()
    future = _last_good_ago(-timedelta(days=30))

    response = await _post(_app(_runner(run_pass), last_good=future, last_attempt=future))

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_marca_futura_con_copia_buena_reciente_la_copia_buena_acota() -> None:
    run_pass = _Pass()

    response = await _post(
        _app(
            _runner(run_pass),
            last_attempt=_last_good_ago(-timedelta(days=30)),
            last_good=_last_good_ago(timedelta(minutes=10)),
        )
    )

    assert response.status_code == 409
    assert 49 * 60 <= response.json()["retry_after_s"] <= 50 * 60 + 1
    assert run_pass.calls == 0


async def test_futura_justo_dentro_de_la_holgura_no_se_descarta_y_el_plazo_no_se_recorta() -> None:
    response = await _post(_app(_runner(_Pass()), last_attempt=_last_good_ago(-(FUTURE_CLOCK_SLACK - timedelta(minutes=1)))))

    assert response.status_code == 409
    expected = (MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS + FUTURE_CLOCK_SLACK - timedelta(minutes=1)).total_seconds()
    assert expected - 5 <= response.json()["retry_after_s"] <= expected + 1


async def _garbage_mark() -> datetime | None:
    raise GarbageAttemptMarkError("la marca de intento de copia no es una fecha valida")


async def test_marca_con_contenido_basura_y_sin_copia_buena_la_pulsacion_es_la_cura() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_attempt=_garbage_mark))

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_marca_con_contenido_basura_y_copia_buena_reciente_la_copia_buena_acota() -> None:
    run_pass = _Pass()

    response = await _post(
        _app(_runner(run_pass), last_attempt=_garbage_mark, last_good=_last_good_ago(timedelta(minutes=10)))
    )

    assert response.status_code == 409
    assert response.json()["code"] == TOO_RECENT_CODE
    assert 49 * 60 <= response.json()["retry_after_s"] <= 50 * 60 + 1
    assert run_pass.calls == 0


async def test_un_directorio_en_el_nombre_de_la_marca_niega_y_nombra_la_causa_real(tmp_path: Path) -> None:
    # Cadena real: lector de disco + ruta, con un doble de la pasada (nunca la real). `os.replace` no sustituye un
    # directorio, asi que aceptar la pulsacion daria un 503 de «marca no escribible» en cada intento.
    (tmp_path / ATTEMPT_MARK_NAME).mkdir()
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_attempt=build_last_attempt_reader(tmp_path)))

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == INTERVAL_UNVERIFIABLE_CODE
    assert "directorio" in body["detail"]
    assert "retire" in body["detail"]
    assert run_pass.calls == 0


@pytest.mark.parametrize(
    "content",
    [b"x" * 1024, b"no es una fecha\n", b"2026-11-25T12:00:00\n"],
    ids=["demasiado_grande", "no_es_fecha", "sin_zona"],
)
async def test_las_otras_basuras_siguen_curandose_con_una_pulsacion(tmp_path: Path, content: bytes) -> None:
    (tmp_path / ATTEMPT_MARK_NAME).write_bytes(content)
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_attempt=build_last_attempt_reader(tmp_path)))

    assert response.status_code == 202
    assert run_pass.calls == 1


async def test_marca_con_fallo_de_es_no_abre_la_puerta_y_nombra_el_volumen_de_instancia() -> None:
    run_pass = _Pass()

    async def io_failure_mark() -> datetime | None:
        raise AttemptMarkIOError("la marca de intento de copia no se pudo leer")

    response = await _post(_app(_runner(run_pass), last_attempt=io_failure_mark))

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == INTERVAL_UNVERIFIABLE_CODE
    assert "volumen de instancia" in body["detail"]
    assert "volumen de copias" not in body["detail"]
    assert run_pass.calls == 0


async def test_copia_buena_ilegible_sigue_nombrando_el_volumen_de_copias() -> None:
    async def unreadable_backups() -> datetime | None:
        raise BackupRootMissingError("raiz ausente")

    response = await _post(_app(_runner(_Pass()), last_good=unreadable_backups))

    assert response.status_code == 503
    assert "volumen de copias" in response.json()["detail"]


async def _unreadable_good_backup() -> datetime | None:
    raise BackupRootMissingError("raiz ausente")


async def _io_failure_mark() -> datetime | None:
    raise AttemptMarkIOError("la marca de intento de copia no se pudo leer")


async def test_copia_buena_ilegible_con_marca_reciente_responde_409_con_el_plazo_real() -> None:
    run_pass = _Pass()

    response = await _post(
        _app(
            _runner(run_pass),
            last_good=_unreadable_good_backup,
            last_attempt=_last_good_ago(timedelta(minutes=10)),
        )
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == TOO_RECENT_CODE
    assert 49 * 60 <= body["retry_after_s"] <= 50 * 60 + 1
    assert run_pass.calls == 0


async def test_copia_buena_ilegible_con_marca_antigua_arranca() -> None:
    run_pass = _Pass(hold=True)
    runner = _runner(run_pass)

    response = await _post(
        _app(
            runner,
            last_good=_unreadable_good_backup,
            last_attempt=_last_good_ago(MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS + timedelta(minutes=1)),
        )
    )

    assert response.status_code == 202
    assert run_pass.calls == 1
    await runner.stop()


async def test_marca_ausente_y_copia_buena_ilegible_es_503_no_instalacion_nueva() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_good=_unreadable_good_backup, last_attempt=_no_good_backup_yet))

    assert response.status_code == 503
    assert response.json()["code"] == INTERVAL_UNVERIFIABLE_CODE
    assert run_pass.calls == 0


async def test_marca_basura_y_copia_buena_ilegible_es_503() -> None:
    run_pass = _Pass()

    response = await _post(_app(_runner(run_pass), last_good=_unreadable_good_backup, last_attempt=_garbage_mark))

    assert response.status_code == 503
    assert run_pass.calls == 0


async def test_marca_con_fallo_de_es_es_503_aunque_la_copia_buena_sea_legible_y_reciente() -> None:
    run_pass = _Pass()

    response = await _post(
        _app(_runner(run_pass), last_good=_last_good_ago(timedelta(minutes=10)), last_attempt=_io_failure_mark)
    )

    assert response.status_code == 503
    assert response.json()["code"] == INTERVAL_UNVERIFIABLE_CODE
    assert "volumen de instancia" in response.json()["detail"]
    assert run_pass.calls == 0


async def test_el_detalle_del_409_distingue_intento_de_copia_buena() -> None:
    from_attempt = await _post(
        _app(_runner(_Pass()), last_attempt=_last_good_ago(timedelta(minutes=10)))
    )
    from_good = await _post(_app(_runner(_Pass()), last_good=_last_good_ago(timedelta(minutes=10))))

    assert from_attempt.status_code == from_good.status_code == 409
    assert "intento" in from_attempt.json()["detail"]
    assert "ultima copia de seguridad es demasiado reciente" not in from_attempt.json()["detail"]
    assert "ultima copia de seguridad es demasiado reciente" in from_good.json()["detail"]
    assert "intento" not in from_good.json()["detail"]


def _instant(value: datetime):
    async def read() -> datetime:
        return value

    return read


async def test_forma_de_produccion_marca_y_copia_buena_del_mismo_segundo_habla_de_la_copia() -> None:
    # La marca lleva microsegundos y el nombre del directorio esta truncado a segundos: tras una copia manual con
    # exito la marca va unos milisegundos POR DELANTE de la copia. Es el caso normal, no un borde.
    good_at = (datetime.now(UTC) - timedelta(minutes=10)).replace(microsecond=0)
    mark_at = good_at + timedelta(milliseconds=512)

    response = await _post(
        _app(_runner(_Pass()), last_good=_instant(good_at), last_attempt=_instant(mark_at))
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "ultima copia de seguridad es demasiado reciente" in detail
    assert "intento" not in detail
    assert "puede no haber dejado" not in detail


async def test_marca_de_verdad_sin_resolver_sigue_hablando_del_intento() -> None:
    now = datetime.now(UTC)
    old_good = (now - timedelta(hours=5)).replace(microsecond=0)
    recent_mark = now - timedelta(minutes=10)

    with_old_good = await _post(
        _app(_runner(_Pass()), last_good=_instant(old_good), last_attempt=_instant(recent_mark))
    )
    without_good = await _post(_app(_runner(_Pass()), last_attempt=_instant(recent_mark)))

    for response in (with_old_good, without_good):
        assert response.status_code == 409
        assert "puede no haber dejado" in response.json()["detail"]


async def test_fallo_inesperado_al_leer_la_marca_nombra_el_volumen_de_instancia() -> None:
    run_pass = _Pass()

    async def unexpected_failure() -> datetime | None:
        raise RuntimeError("fallo imprevisto")

    response = await _post(_app(_runner(run_pass), last_attempt=unexpected_failure))

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == INTERVAL_UNVERIFIABLE_CODE
    assert "volumen de instancia" in body["detail"]
    assert "volumen de copias" not in body["detail"]
    assert run_pass.calls == 0


@pytest.mark.parametrize("reader", ["good", "attempt"])
async def test_base_caida_al_comprobar_el_intervalo_es_transitoria_y_lleva_plazo(reader: str) -> None:
    run_pass = _Pass()

    async def database_down() -> datetime | None:
        raise DatabaseUnavailableError("sin base")

    kwargs = {"last_good": database_down} if reader == "good" else {"last_attempt": database_down}

    response = await _post(_app(_runner(run_pass), **kwargs))

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "unavailable" != INTERVAL_UNVERIFIABLE_CODE
    assert body["retry_after_s"] > 0
    assert response.headers["retry-after"] == str(body["retry_after_s"])
    assert run_pass.calls == 0


def test_con_runner_los_tres_cables_son_obligatorios() -> None:
    runner = _runner(_Pass())
    wired = {
        "read_last_good_backup_at": _no_good_backup_yet,
        "read_last_attempt_at": _no_good_backup_yet,
        "audit_request": _Audit(),
    }
    for missing in wired:
        with pytest.raises(ValueError, match=missing):
            build_admin_backup_router(_read_status, runner, **{k: v for k, v in wired.items() if k != missing})


def _seed_instance(tmp_path: Path, now: datetime) -> Path:
    """Directorio de instancia con: una copia buena de hace 3 h, una mas nueva a medias (`.partial`) y un nombre
    futuro sin manifiesto. Solo la primera cuenta."""
    instance_dir = tmp_path / "inst"
    instance_dir.mkdir()
    good_at = (now - timedelta(hours=3)).replace(microsecond=0)
    _make_backup(instance_dir, good_at.strftime("%Y%m%dT%H%M%SZ"))
    (instance_dir / f"{(now - timedelta(minutes=5)).strftime('%Y%m%dT%H%M%SZ')}.partial").mkdir()
    (instance_dir / (now + timedelta(days=2)).strftime("%Y%m%dT%H%M%SZ")).mkdir()
    return instance_dir


def test_el_lector_de_disco_devuelve_el_instante_de_la_copia_buena_y_no_el_de_partial_ni_futuro(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    instance_dir = _seed_instance(tmp_path, now)

    instant = _newest_good_backup_instant(instance_dir, now)

    assert instant == (now - timedelta(hours=3)).replace(microsecond=0)


class _MirrorEngine:
    """El lector real solo pasa el motor a `read_mirror_state`, que se dobla en cada prueba."""


def _real_good_reader(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_id: str):
    from melora.interfaces.http.routes import admin_backup as module

    async def fake_mirror(_engine):
        return SimpleNamespace(instance_id=instance_id)

    monkeypatch.setattr(module, "read_mirror_state", fake_mirror)
    return build_last_good_backup_reader(_MirrorEngine(), SimpleNamespace(backup_dir=str(tmp_path)))


async def test_el_lector_real_compone_el_directorio_y_devuelve_la_copia_buena(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = datetime.now(UTC)
    _seed_instance(tmp_path, now)

    instant = await _real_good_reader(monkeypatch, tmp_path, "inst")()

    assert instant == (now - timedelta(hours=3)).replace(microsecond=0)


async def test_el_lector_real_rechaza_un_instance_id_que_no_es_un_componente_seguro(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ValueError):
        await _real_good_reader(monkeypatch, tmp_path, "../fuera")()


def _real_status_reader(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, instance_id: str):
    from melora.interfaces.http.routes import admin_backup as module

    async def fake_mirror(_engine):
        return SimpleNamespace(instance_id=instance_id)

    async def lock_is_held(_engine):
        return False

    monkeypatch.setattr(module, "read_mirror_state", fake_mirror)
    monkeypatch.setattr(module, "backup_pass_lock_is_held", lock_is_held)
    settings = SimpleNamespace(
        backup_dir=str(tmp_path),
        db_backup=SimpleNamespace(password=None),
        nightly_backup_enabled=False,
        backup_timezone=UTC,
    )
    return module.build_backup_status_reader(_MirrorEngine(), settings, tmp_path / "marks")


async def test_el_lector_de_estado_rechaza_un_instance_id_que_no_es_un_componente_seguro(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for unsafe in ("../fuera", "..", "a/b", ""):
        with pytest.raises(ValueError):
            await _real_status_reader(monkeypatch, tmp_path, unsafe)()


async def test_el_lector_de_estado_sigue_leyendo_con_un_instance_id_valido(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _seed_instance(tmp_path, datetime.now(UTC))

    body = await _real_status_reader(monkeypatch, tmp_path, "inst")()

    assert body["retained_count"] == 1


async def test_last_good_backup_at_de_la_nocturna_rechaza_un_instance_id_que_no_es_un_componente_seguro(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from melora.interfaces.http import app as app_module

    async def fake_mirror(_engine):
        return SimpleNamespace(instance_id="../fuera")

    monkeypatch.setattr(app_module, "read_mirror_state", fake_mirror)
    reader = app_module.build_last_good_backup_at(_MirrorEngine(), str(tmp_path))  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        await reader()


async def test_last_good_backup_at_de_la_nocturna_sigue_leyendo_con_un_instance_id_valido(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from melora.interfaces.http import app as app_module

    now = datetime.now(UTC)
    _seed_instance(tmp_path, now)

    async def fake_mirror(_engine):
        return SimpleNamespace(instance_id="inst")

    monkeypatch.setattr(app_module, "read_mirror_state", fake_mirror)
    reader = app_module.build_last_good_backup_at(_MirrorEngine(), str(tmp_path))  # type: ignore[arg-type]

    assert await reader() == (now - timedelta(hours=3)).replace(microsecond=0)


async def test_el_lector_real_traduce_la_base_caida_y_conserva_la_causa(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from sqlalchemy.exc import OperationalError

    from melora.interfaces.http.routes import admin_backup as module

    cause = OperationalError("SELECT 1", {}, Exception("caida"))

    async def broken(_engine):
        raise cause

    monkeypatch.setattr(module, "read_mirror_state", broken)
    reader = build_last_good_backup_reader(_MirrorEngine(), SimpleNamespace(backup_dir=str(tmp_path)))

    with pytest.raises(DatabaseUnavailableError) as raised:
        await reader()

    assert raised.value.__cause__ is cause


async def test_el_lector_real_de_la_marca_distingue_ausente_escrita_e_ilegible(tmp_path: Path) -> None:
    reader = build_last_attempt_reader(tmp_path)
    assert await reader() is None

    attempt = datetime(2026, 11, 25, 9, 30, 0, tzinfo=UTC)
    write_attempt_mark(tmp_path, now=attempt)
    assert await reader() == attempt

    (tmp_path / ATTEMPT_MARK_NAME).write_text("no es una fecha", encoding="utf-8")
    with pytest.raises(UnreadableAttemptMarkError):
        await reader()


async def test_ruta_con_los_lectores_reales_compuestos_sobre_un_disco_sembrado(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = datetime.now(UTC)
    _seed_instance(tmp_path, now)
    mark_directory = tmp_path / "marks"
    mark_directory.mkdir()
    good_reader = _real_good_reader(monkeypatch, tmp_path, "inst")
    attempt_reader = build_last_attempt_reader(mark_directory)

    # Copia buena de hace 3 h y sin marca: se puede.
    run_pass = _Pass()
    assert (await _post(_app(_runner(run_pass), last_good=good_reader, last_attempt=attempt_reader))).status_code == 202

    # Con la marca de un intento fallido de hace 10 min, el mismo disco bloquea.
    write_attempt_mark(mark_directory, now=now - timedelta(minutes=10))
    blocked = await _post(_app(_runner(_Pass()), last_good=good_reader, last_attempt=attempt_reader))
    assert blocked.status_code == 409
    assert blocked.json()["code"] == TOO_RECENT_CODE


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


async def test_ninguna_ruta_absoluta_en_el_cuerpo_de_las_negativas() -> None:
    for status in (BackupPassStatus.SKIPPED_LOCK_BUSY, BackupPassStatus.SKIPPED_RESTORE_PENDING):
        text = (await _post(_app(_runner(_Pass(status))))).text
        assert "/data/" not in text and "\\" not in text
    text = (await _post(_app(_runner(_Pass(), configured=False)))).text
    assert "/data/" not in text and "\\" not in text
