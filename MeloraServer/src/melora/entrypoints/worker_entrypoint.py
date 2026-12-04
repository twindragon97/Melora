"""`melora worker`: comprueba el esquema y entra en el bucle de latido."""

from __future__ import annotations

import asyncio
import logging

from melora.data.connection_failure import DATABASE_REJECTED_EXIT_CODE, log_unexpected_startup_failure
from melora.platform.config import Settings
from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
from melora.platform.config_validation import log_configuration_errors, validate_configuration
from melora.platform.errors import DatabaseRejectedError, DatabaseUnavailableError, SchemaMismatchError
from melora.platform.storage_access import StorageAccessError, check_writable_dir
from melora.worker.main import run as run_worker_loop

logger = logging.getLogger(__name__)


def run(settings: Settings, *, configuration_validated: bool = False) -> int:
    # La CLI ya valida antes de configurar el logging; repetirlo duplicaría los avisos de arranque.
    if not configuration_validated:
        configuration_errors = validate_configuration()
        if configuration_errors:
            log_configuration_errors(configuration_errors, logger)
            return 1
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
    except DatabaseRejectedError as exc:
        logger.error("PostgreSQL rechazó la conexión: %s", exc)
        return DATABASE_REJECTED_EXIT_CODE
    except Exception as exc:  # noqa: BLE001 - fallo inesperado en el arranque: el worker no sigue
        log_unexpected_startup_failure(logger, exc, phase="el arranque del worker", outcome="el worker termina")
        return 1
    return 0
