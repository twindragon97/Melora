"""`melora worker`: comprueba el esquema y entra en el bucle de latido."""

from __future__ import annotations

import asyncio
import logging

from melora.platform.config import Settings
from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
from melora.platform.errors import DatabaseUnavailableError, SchemaMismatchError
from melora.platform.storage_access import StorageAccessError, check_writable_dir
from melora.worker.main import run as run_worker_loop

logger = logging.getLogger(__name__)


def run(settings: Settings) -> int:
    # Antes de reclamar jobs: sin escritura en media, cada descarga fallaría tarde.
    try:
        check_writable_dir(DEFAULT_MEDIA_ROOT)
    except StorageAccessError as exc:
        logger.error("%s", exc)
        return 1
    try:
        asyncio.run(run_worker_loop(settings))
    except SchemaMismatchError as exc:
        logger.error("%s", exc)
        return 1
    except DatabaseUnavailableError as exc:
        logger.error("PostgreSQL no está disponible: %s", exc)
        return 1
    return 0
