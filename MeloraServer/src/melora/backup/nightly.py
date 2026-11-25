"""Bucle de la copia nocturna (ADR-0044 decision 1; m25-backup.md; D-393).

Vive en `api`, al lado de `run_periodic_flush`, y se arranca igual (como tarea que se cancela al apagar).
No toma ningun cerrojo: la exclusion entre replicas la da la clave 15 DENTRO de `run_backup_pass`. Tampoco
escribe ni lee la marca de fallo: la escribe la pasada.

Cadencia (D-393, decision del owner): UNA HORA FIJA, las 03:00 HORA LOCAL DEL SERVIDOR (no UTC, no un
intervalo). Con un intervalo cada reinicio desplazaria la copia hasta caer en horas de uso, y la copia lee
el volumen de medios entero. Es hora local porque el proposito es «cuando no uso la aplicacion», tambien al
cambiar la hora en marzo y octubre.

Servidor apagado a las 03:00: AL ARRANCAR se hace la copia si el ultimo hueco de las 03:00 ya pasado no
tiene copia buena. Como se comprueba: se calcula el INSTANTE del ultimo hueco (la ultima 03:00 local que
ya paso) y se compara con el instante de la copia buena mas reciente. Se compara en INSTANTES (UTC), no en
fechas: el nombre de una copia esta en UTC y «hoy» es local, y comparar fechas se equivocaria en las horas
del borde (p. ej. una copia a las 23:30 UTC es del dia siguiente en un servidor a UTC+2). Sin copias buenas
(servidor recien instalado) tambien «toca». Si arrancas a las 01:00 y la ultima copia es del hueco de
anteayer-ayer, el hueco de hoy aun no ha llegado y no se hace nada: se hara a las 03:00. La tolerancia es
`MANIFEST_NAME_TOLERANCE` (el nombre trunca a segundos); no se define ninguna constante de reloj nueva.
Si la comprobacion falla, se hace la copia (un duplicado cuesta menos que quedarse sin ninguna).

Cambio de hora (regla PROPIA, simple): el hueco de un dia es «la primera vez que el reloj de pared marca
`run_hour`». Si esa hora NO EXISTE (salto hacia adelante), se resuelve al instante en que acaba el salto
(el primer instante real posterior), una sola vez. Si EXISTE DOS VECES (salto hacia atras), se usa la
primera aparicion, y como tras ejecutarse el siguiente hueco se calcula estrictamente despues de ese
instante, la segunda aparicion no dispara otra copia. El sueno se calcula como diferencia de instantes UTC,
asi que nunca depende de cuantas horas tenga el dia. Con 03:00 en Europa o America la hora existe una vez
y las reglas anteriores solo importan en zonas cuyo cambio cae a esa hora.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus, run_backup_pass
from melora.backup.database_dump import TIMESTAMP_FORMAT
from melora.backup.retention import MANIFEST_NAME_TOLERANCE
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

NIGHTLY_HOUR = 3


def _utc_now() -> datetime:
    return datetime.now(UTC)


def backup_instant(directory: Path) -> datetime | None:
    """Instante (UTC) que lleva en el nombre un directorio de copia, o `None` si no es un nombre de copia."""
    try:
        return datetime.strptime(directory.name, TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


def _slot_instant(day: date, run_hour: int, zone: tzinfo | None) -> datetime:
    """El instante UTC del hueco de ese dia local. `zone=None` es la zona del sistema."""
    wall = datetime.combine(day, time(run_hour))
    if zone is None:
        # Un naive se interpreta en la zona del sistema (con fold=0: primera aparicion; en un hueco, el
        # offset previo, que cae justo despues del salto).
        return wall.astimezone(UTC)
    return wall.replace(tzinfo=zone).astimezone(UTC)


def next_run_instant(now: datetime, run_hour: int, zone: tzinfo | None) -> datetime:
    """El primer hueco ESTRICTAMENTE posterior a `now`, en UTC."""
    today = now.astimezone(zone).date()
    for day in (today, today + timedelta(days=1)):
        slot = _slot_instant(day, run_hour, zone)
        if slot > now:
            return slot
    # Dos candidatos bastan: manana siempre es posterior. Solo se llega aqui con un reloj incoherente.
    return _slot_instant(today + timedelta(days=2), run_hour, zone)


def last_slot_instant(now: datetime, run_hour: int, zone: tzinfo | None) -> datetime:
    """El ultimo hueco que ya paso (<= `now`), en UTC."""
    today = now.astimezone(zone).date()
    for day in (today, today - timedelta(days=1)):
        slot = _slot_instant(day, run_hour, zone)
        if slot <= now:
            return slot
    return _slot_instant(today - timedelta(days=2), run_hour, zone)


def error_class(error: Exception | None) -> str | None:
    """Solo la CLASE: el mensaje de una excepcion de disco o de `pg_dump` puede llevar rutas."""
    return None if error is None else type(error).__name__


def result_body(outcome: BackupPassOutcome, finished_at: datetime) -> dict[str, Any]:
    """Cuerpo de un resultado de pasada para la ruta de estado: `status` y la CLASE de cada error, nada mas."""
    return {
        "status": outcome.status.value,
        "finished_at": finished_at.astimezone(UTC).isoformat(),
        "error": error_class(outcome.error),
        "attempt_mark_error": error_class(outcome.attempt_mark_error),
        "retention_error": error_class(outcome.retention_error),
        "partial_sweep_error": error_class(outcome.partial_sweep_error),
    }


class NightlyResultMemory:
    """Recuerda el ULTIMO resultado de la copia nocturna, SOLO EN MEMORIA: se pierde al reiniciar `api`.

    Existe porque un fallo anterior a la marca del intento (la base caida al tomar la clave 15, un
    `restore-pending` ilegible) no deja rastro en disco, y la nocturna corre de madrugada sin que nadie mire.
    Es la hermana de `ManualBackupRunner.last_result`: misma forma de cuerpo.

    Un salto por cerrojo ocupado NO pisa un resultado ya recordado: es normal con varias replicas, no hizo nada
    y borraria la unica senal de un fallo anterior. Solo se recuerda si aun no hay ninguno. Cualquier otro
    estado (incluido `restore-pending`, que es una copia no hecha) si pisa.
    """

    def __init__(self) -> None:
        self._last_result: dict[str, Any] | None = None

    @property
    def last_result(self) -> dict[str, Any] | None:
        return self._last_result

    def record(self, outcome: BackupPassOutcome, finished_at: datetime) -> None:
        if outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY and self._last_result is not None:
            return
        self._last_result = result_body(outcome, finished_at)


def _log_outcome(outcome: BackupPassOutcome) -> None:
    if outcome.status is BackupPassStatus.DONE:
        logger.info("backup.nightly_done")
    elif outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY:
        # Normal con varias replicas: otra tiene la clave 15.
        logger.info("backup.nightly_skipped_lock_busy")
    elif outcome.status is BackupPassStatus.SKIPPED_RESTORE_PENDING:
        # Correcto y esperado (la guarda protege la restauracion), pero la copia de esa noche NO se hizo:
        # mas que rutina y menos que fallo, asi que warning. Con error se gastaria la senal de nightly_failed.
        logger.warning("backup.nightly_skipped_restore_pending")
    elif outcome.status is BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE:
        # Nivel error a proposito, NO info como los otros saltos: no es una restauracion legitima ni rutina,
        # es que el servidor no puede leer su volumen de instancia y por tanto no sabe si hay una restauracion
        # en curso. La copia de esa noche no se hizo y hay algo roto que arreglar. No bajarlo por parecerse a
        # los demas saltos.
        logger.error("backup.nightly_skipped_restore_unverifiable")
    elif outcome.status is BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE:
        # Rama defensiva: la nocturna NO activa `require_attempt_mark`, asi que no deberia llegar aqui. Si llega,
        # la copia no se hizo y el volumen de instancia esta roto: nivel error.
        logger.error("backup.nightly_skipped_attempt_mark_unwritable")
    elif outcome.status is BackupPassStatus.FAILED:
        error_type = type(outcome.error).__name__ if outcome.error is not None else "unknown"
        logger.error("backup.nightly_failed (%s)", error_type)
    else:
        # Un estado nuevo sin rama no debe pasar por fallo de copia: se dice que es un estado sin tratar.
        logger.error("backup.nightly_unhandled_status (%s)", outcome.status)
    # Ninguno de los tres convierte la copia en fallida: solo se deja constancia.
    if outcome.retention_error is not None:
        logger.error("backup.nightly_retention_failed (%s)", type(outcome.retention_error).__name__)
    if outcome.attempt_mark_error is not None:
        logger.error("backup.nightly_attempt_mark_failed (%s)", type(outcome.attempt_mark_error).__name__)
    if outcome.partial_sweep_error is not None:
        logger.error("backup.nightly_partial_sweep_failed (%s)", type(outcome.partial_sweep_error).__name__)


async def _is_backup_due(
    last_good_backup_at: Callable[[], Awaitable[datetime | None]],
    now: datetime,
    run_hour: int,
    zone: tzinfo | None,
) -> bool:
    try:
        last = await last_good_backup_at()
    except Exception as error:  # noqa: BLE001 - sin saber si hay copia, mejor un duplicado que ninguna
        logger.error("backup.nightly_startup_check_error (%s)", type(error).__name__)
        return True
    if last is None:
        return True
    return last < last_slot_instant(now, run_hour, zone) - MANIFEST_NAME_TOLERANCE


async def run_nightly_backup_loop(
    lock_engine: AsyncEngine,
    settings: Settings,
    keyring_provider: Callable[[], Keyring],
    *,
    last_good_backup_at: Callable[[], Awaitable[datetime | None]],
    run_pass: Callable[..., Awaitable[BackupPassOutcome]] = run_backup_pass,
    run_hour: int = NIGHTLY_HOUR,
    clock: Callable[[], datetime] = _utc_now,
    zone: tzinfo | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    memory: NightlyResultMemory | None = None,
    **backup_options: Any,
) -> None:
    """Copia a una hora fija local; se detiene al cancelar la tarea. Un fallo se registra (solo el tipo) y el bucle sigue.

    `last_good_backup_at` devuelve el instante UTC de la copia buena mas reciente (o `None` si no hay): el
    directorio de la instancia lo conoce quien monta la app, no este bucle (ver `backup_instant`).
    `clock` devuelve un instante con zona; `zone=None` es la zona local del sistema.

    El llavero entra como PROVEEDOR y se llama en cada pasada, dentro del `try`: `create_app` es sincrona y
    Uvicorn la llama dentro de un bucle activo, asi que el llavero se carga al primer uso (`_lazy_keyring`)
    y no al construir la app. Un valor ya resuelto obligaria a resolverlo al construir, y quedaria congelado
    mientras viva el servidor. Si cargarlo falla, falla esa pasada y no el bucle. No «simplificar» a un valor.
    """

    async def one_pass() -> None:
        try:
            outcome = await run_pass(lock_engine, settings, keyring_provider(), **backup_options)
            _log_outcome(outcome)
        except Exception as error:  # noqa: BLE001 - ultima linea: un bucle muerto deja al servidor sin copias en silencio
            logger.error("backup.nightly_loop_error (%s)", type(error).__name__)
            outcome = BackupPassOutcome(BackupPassStatus.FAILED, error=error)
        if memory is not None:
            memory.record(outcome, clock())

    if await _is_backup_due(last_good_backup_at, clock(), run_hour, zone):
        await one_pass()
    not_before = clock()
    while True:
        target = next_run_instant(not_before, run_hour, zone)
        await sleep(max(0.0, (target - clock()).total_seconds()))
        await one_pass()
        # Si el sueno desperto unos ms antes del hueco, el siguiente se calcula desde el hueco, no desde
        # el reloj: asi no se repite la copia del mismo hueco.
        not_before = max(clock(), target)
