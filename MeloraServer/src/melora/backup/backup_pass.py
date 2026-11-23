"""Una pasada de copia bajo la clave 15 (ADR-0044 decision 1; m25-backup.md).

La nocturna y el boton «Back up now» llaman a esta misma funcion. El resultado distingue las tres
salidas para que quien la pide no confunda «no se hizo porque ya habia una» con «se hizo» ni con «fallo».
Tras una copia hecha aplica la retencion (`retention.py`). No incluye enlazado, barrido de `.partial`, marca de fallo ni programador: son piezas aparte.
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
from melora.backup.retention import RetentionResult, purge_old_backups
from melora.data.advisory_lock import try_hold_backup_pass_lock
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)


class BackupPassStatus(StrEnum):
    DONE = "done"
    SKIPPED_LOCK_BUSY = "skipped_lock_busy"
    FAILED = "failed"


@dataclass(frozen=True)
class BackupPassOutcome:
    status: BackupPassStatus
    backup: DatabaseBackupResult | None = None
    error: Exception | None = None
    # Un fallo del purgado NO convierte la copia en fallida: status sigue DONE y el fallo vive aqui.
    retention: RetentionResult | None = None
    retention_error: Exception | None = None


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
    **backup_options: Any,
) -> BackupPassOutcome:
    """Ejecuta UNA pasada. Un fallo de la copia vuelve como valor (el llamador es un bucle de `api` que
    no debe morir); la cancelacion y las salidas del proceso si se propagan. La clave 15 se suelta siempre.
    Un fallo al tomar la clave (base caida) tambien es un fallo de la pasada.
    """
    try:
        async with try_hold_backup_pass_lock(lock_engine) as held:
            if held is None:
                return BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY)
            backup = await create_backup(settings, keyring, **backup_options)
            # Se purga SOLO con la copia nueva ya finalizada: si la copia fallara, no habriamos borrado nada.
            retention, retention_error = await _purge_after_backup(purge, backup)
            return BackupPassOutcome(
                BackupPassStatus.DONE, backup=backup, retention=retention, retention_error=retention_error
            )
    except Exception as error:
        # Sin el contenido del error en claro hacia fuera: el llamador decide que persistir.
        logger.error("La pasada de copia fallo: %s", type(error).__name__)
        return BackupPassOutcome(BackupPassStatus.FAILED, error=error)
