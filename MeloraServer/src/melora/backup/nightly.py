"""Bucle de la copia nocturna (ADR-0044 decision 1; m25-backup.md).

Vive en `api`, al lado de `run_periodic_flush`, y se arranca igual (como tarea que se cancela al apagar).
No toma ningun cerrojo: la exclusion entre replicas la da la clave 15 DENTRO de `run_backup_pass`. Tampoco
escribe ni lee la marca de fallo: la escribe la pasada.

Cadencia: ni el ADR-0044 ni m25-backup.md fijan una hora de reloj ni un intervalo (solo dicen que la
ventana la decide el peso de los ficheros, medido en ~3 s). Es una decision PROPIA y pendiente del owner:
un intervalo inyectado, por omision 24 h, contado desde el arranque (duerme antes de la primera pasada,
como `run_periodic_flush`). No es una hora de reloj: tras reiniciar, la copia se desplaza.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus, run_backup_pass
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

NIGHTLY_INTERVAL_SECONDS = 24 * 60 * 60


def _log_outcome(outcome: BackupPassOutcome) -> None:
    if outcome.status is BackupPassStatus.DONE:
        logger.info("backup.nightly_done")
    elif outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY:
        # Normal con varias replicas: otra tiene la clave 15.
        logger.info("backup.nightly_skipped_lock_busy")
    else:
        error_type = type(outcome.error).__name__ if outcome.error is not None else "unknown"
        logger.error("backup.nightly_failed (%s)", error_type)
    if outcome.retention_error is not None:
        # No convierte la copia en fallida: solo se deja constancia.
        logger.error("backup.nightly_retention_failed (%s)", type(outcome.retention_error).__name__)


async def run_nightly_backup_loop(
    lock_engine: AsyncEngine,
    settings: Settings,
    keyring_provider: Callable[[], Keyring],
    *,
    run_pass: Callable[..., Awaitable[BackupPassOutcome]] = run_backup_pass,
    interval_seconds: float = NIGHTLY_INTERVAL_SECONDS,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    **backup_options: Any,
) -> None:
    """Copia periodica; se detiene al cancelar la tarea. Un fallo se registra (solo el tipo) y el bucle sigue.

    El llavero entra como PROVEEDOR y se llama en cada vuelta, dentro del `try`: `create_app` es sincrona y
    Uvicorn la llama dentro de un bucle activo, asi que el llavero se carga al primer uso (`_lazy_keyring`)
    y no al construir la app. Un valor ya resuelto obligaria a resolverlo al construir, y quedaria congelado
    mientras viva el servidor. Si cargarlo falla, falla esa pasada y no el bucle. No «simplificar» a un valor.
    """
    while True:
        await sleep(interval_seconds)
        try:
            outcome = await run_pass(lock_engine, settings, keyring_provider(), **backup_options)
            _log_outcome(outcome)
        except Exception as error:  # noqa: BLE001 - ultima linea: un bucle muerto deja al servidor sin copias en silencio
            logger.error("backup.nightly_loop_error (%s)", type(error).__name__)
