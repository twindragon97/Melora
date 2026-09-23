"""`melora worker`: comprueba el esquema y entra en el bucle de latido."""

from __future__ import annotations

import asyncio
import logging

from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError, SchemaMismatchError
from melora.worker.main import run as run_worker_loop

logger = logging.getLogger(__name__)


def run(settings: Settings) -> int:
    try:
        asyncio.run(run_worker_loop(settings))
    except SchemaMismatchError as exc:
        logger.error("%s", exc)
        return 1
    except DatabaseUnavailableError as exc:
        logger.error("PostgreSQL no está disponible: %s", exc)
        return 1
    return 0
