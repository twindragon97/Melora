"""Una pasada de copia bajo la clave 15 (ADR-0044 decision 1; m25-backup.md).

La nocturna y el boton «Back up now» llaman a esta misma funcion. El resultado distingue las tres
salidas para que quien la pide no confunda «no se hizo porque ya habia una» con «se hizo» ni con «fallo».
No incluye retencion, enlazado, barrido de `.partial`, marca de fallo ni programador: son piezas aparte.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.database_dump import DatabaseBackupResult, create_database_backup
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


async def run_backup_pass(
    lock_engine: AsyncEngine,
    settings: Settings,
    keyring: Keyring,
    *,
    create_backup: Callable[..., Awaitable[DatabaseBackupResult]] = create_database_backup,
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
            return BackupPassOutcome(BackupPassStatus.DONE, backup=backup)
    except Exception as error:
        # Sin el contenido del error en claro hacia fuera: el llamador decide que persistir.
        logger.error("La pasada de copia fallo: %s", type(error).__name__)
        return BackupPassOutcome(BackupPassStatus.FAILED, error=error)
