"""Una pasada de copia bajo la clave 15 (ADR-0044 decision 1; m25-backup.md).

La nocturna y el boton «Back up now» llaman a esta misma funcion. El resultado distingue las tres
salidas para que quien la pide no confunda «no se hizo porque ya habia una» con «se hizo» ni con «fallo».
Tras una copia hecha aplica la retencion (`retention.py`). No incluye enlazado ni programador: son piezas aparte.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.database_dump import DatabaseBackupResult, create_database_backup
from melora.backup.failure_mark import write_attempt_mark
from melora.backup.partial_sweep import PartialSweepResult, sweep_partial_backups
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.backup.retention import RetentionResult, purge_old_backups
from melora.data.advisory_lock import try_hold_backup_pass_lock
from melora.platform.config import Settings, security_journal_directory
from melora.platform.keyring import Keyring
from melora.platform.safe_read import path_presence

logger = logging.getLogger(__name__)


class BackupPassStatus(StrEnum):
    DONE = "done"
    SKIPPED_LOCK_BUSY = "skipped_lock_busy"
    SKIPPED_RESTORE_PENDING = "skipped_restore_pending"
    # No se pudo determinar si existe `restore-pending` (volumen ilegible, permisos): no es «hay restauracion»,
    # y decirlo asi manda al operador a buscar algo que no existe. Se niega igual: no saber es no copiar.
    SKIPPED_RESTORE_UNVERIFIABLE = "skipped_restore_unverifiable"
    # Solo con `require_attempt_mark`: la marca del intento no se pudo escribir y no se volco nada. El error
    # vuelve en `attempt_mark_error`.
    SKIPPED_ATTEMPT_MARK_UNWRITABLE = "skipped_attempt_mark_unwritable"
    FAILED = "failed"


@dataclass(frozen=True)
class BackupPassOutcome:
    status: BackupPassStatus
    backup: DatabaseBackupResult | None = None
    error: Exception | None = None
    # Un fallo del purgado NO convierte la copia en fallida: status sigue DONE y el fallo vive aqui.
    retention: RetentionResult | None = None
    retention_error: Exception | None = None
    # Igual para el barrido de `.partial`: ni lo hecho ni su fallo cambian el estado.
    partial_sweep: PartialSweepResult | None = None
    partial_sweep_error: Exception | None = None
    # Si la marca del intento no se pudo escribir la copia se intento igual; el fallo se nombra aqui para
    # que la API lo asome (sin marca, un fallo de esta copia no se vera como fallo).
    attempt_mark_error: Exception | None = None


async def _sweep_after_backup(
    sweep: Callable[..., PartialSweepResult], backup: DatabaseBackupResult
) -> tuple[PartialSweepResult | None, Exception | None]:
    # El directorio de la instancia se deriva de la copia nueva (igual que la retencion): nadie lo pasa, asi
    # que no se puede olvidar. `exclude` protege la copia recien hecha de ser tomada por un resto.
    try:
        return await asyncio.to_thread(sweep, backup.directory.parent, exclude=backup.directory), None
    except Exception as error:
        logger.error("El barrido de copias a medias fallo: %s", type(error).__name__)
        return None, error


async def _mark_attempt(
    write_mark: Callable[[Path], None], instance_directory: Path
) -> Exception | None:
    try:
        await asyncio.to_thread(write_mark, instance_directory)
    except Exception as error:
        logger.error("No se pudo escribir la marca del intento de copia: %s", type(error).__name__)
        return error
    return None


async def _purge_after_backup(
    purge: Callable[[Path], RetentionResult], backup: DatabaseBackupResult
) -> tuple[RetentionResult | None, Exception | None]:
    try:
        return await asyncio.to_thread(purge, backup.directory), None
    except Exception as error:
        logger.error("La retencion de copias fallo: %s", type(error).__name__)
        return None, error


async def run_backup_pass(
    lock_engine: AsyncEngine,
    settings: Settings,
    keyring: Keyring,
    *,
    create_backup: Callable[..., Awaitable[DatabaseBackupResult]] = create_database_backup,
    purge: Callable[[Path], RetentionResult] = purge_old_backups,
    sweep: Callable[..., PartialSweepResult] = sweep_partial_backups,
    write_mark: Callable[[Path], None] = write_attempt_mark,
    instance_directory: Path | None = None,
    require_attempt_mark: bool = False,
    **backup_options: Any,
) -> BackupPassOutcome:
    """Ejecuta UNA pasada. Un fallo de la copia vuelve como valor (el llamador es un bucle de `api` que
    no debe morir); la cancelacion y las salidas del proceso si se propagan. La clave 15 se suelta siempre.
    Un fallo al tomar la clave (base caida) tambien es un fallo de la pasada.

    Orden dentro de la clave 15: comprobar `restore-pending` -> marcar el intento -> volcar -> barrer
    `.partial` -> retencion.

    - `restore-pending` va dentro de la pasada (y no en el programador) para proteger tambien a «Back up now»:
      `api` mira la compuerta solo al arrancar y `melora restore` no toma la clave 15, asi que una restauracion
      empezada con `api` en marcha volcaria una base a medio restaurar y la daria por buena.
    - El barrido va DESPUES de volcar, con el directorio derivado de `backup.directory.parent` y
      `exclude=backup.directory` para no tocar la copia nueva. Asi no hay parametro que olvidar y el barrido
      corre siempre que la copia salga. Coste aceptado: si el volcado falla no se barre, y los restos se
      limpian en la siguiente pasada que funcione (el barrido existe para restos viejos, y la retencion, que
      libera mucho mas, tambien corre solo tras un volcado bueno). Un fallo del barrido no cambia el estado.
    - La marca se escribe dentro de la clave (un turno saltado por cerrojo ocupado no la adelanta) y antes de
      volcar. Si falla, por omision la copia se intenta igual y el fallo vuelve en `attempt_mark_error`
      (decision para la nocturna: desatendida y una vez al dia, como mucho deja un resto diario).
    - Con `require_attempt_mark=True` (camino manual) un fallo de la marca NIEGA la pasada antes de volcar:
      devuelve `SKIPPED_ATTEMPT_MARK_UNWRITABLE` con el error en `attempt_mark_error` y no llama a `create_backup`.
      Sin marca la referencia del intervalo minimo nunca avanzaria y cada pulsacion dejaria otro `.partial`.

    `instance_directory` (marca `restore-pending` y marca del intento) por defecto es el volumen de instancia.
    """
    marker_directory = instance_directory or security_journal_directory()
    try:
        async with try_hold_backup_pass_lock(lock_engine) as held:
            if held is None:
                return BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY)
            # `path_presence` cuenta un enlace colgante como presente y devuelve `None` si no se pudo determinar
            # (EACCES, montaje a medias). Es una compuerta: no saber = no copiar, porque volcar una base a medio
            # restaurar la daria por buena. `os.path.lexists` devolvia `False` ante cualquier `OSError`.
            presence = await asyncio.to_thread(path_presence, marker_directory / RESTORE_MARKER_NAME)
            if presence is None:
                logger.error("No se pudo comprobar `restore-pending`: la pasada de copia no se hace")
                return BackupPassOutcome(BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE)
            if presence:
                logger.warning("Hay una restauracion en curso: la pasada de copia no se hace")
                return BackupPassOutcome(BackupPassStatus.SKIPPED_RESTORE_PENDING)
            attempt_mark_error = await _mark_attempt(write_mark, marker_directory)
            if attempt_mark_error is not None and require_attempt_mark:
                return BackupPassOutcome(
                    BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE, attempt_mark_error=attempt_mark_error
                )
            backup = await create_backup(settings, keyring, **backup_options)
            partial_sweep, partial_sweep_error = await _sweep_after_backup(sweep, backup)
            # Se purga SOLO con la copia nueva ya finalizada: si la copia fallara, no habriamos borrado nada.
            retention, retention_error = await _purge_after_backup(purge, backup)
            return BackupPassOutcome(
                BackupPassStatus.DONE,
                backup=backup,
                retention=retention,
                retention_error=retention_error,
                partial_sweep=partial_sweep,
                partial_sweep_error=partial_sweep_error,
                attempt_mark_error=attempt_mark_error,
            )
    except Exception as error:
        # Sin el contenido del error en claro hacia fuera: el llamador decide que persistir.
        logger.error("La pasada de copia fallo: %s", type(error).__name__)
        return BackupPassOutcome(BackupPassStatus.FAILED, error=error)
