"""`melora api`: fase de preparación sin socket, después Uvicorn.

Implementa únicamente los pasos 1 y 6 de ADR-0010 §3.3.1:

1. Conectar como `melora_owner`, tomar el advisory lock de la clave 1,
   aplicar migraciones, liberar el lock y descartar las credenciales de
   `melora_owner`.
6. Solo entonces lanzar Uvicorn, que sirve como `melora_app`.

Los pasos 2-5 (compuerta de restauración D-86, bootstrap del Owner) no
existen todavía: M1 es solo el núcleo técnico y no incluye autenticación ni
usuarios.
"""

from __future__ import annotations

import asyncio
import logging

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError, MigrationLockTimeoutError

logger = logging.getLogger(__name__)


def run(settings: Settings) -> int:
    """Ejecuta la fase de preparación y, si tiene éxito, sirve por HTTP.

    Devuelve el código de salida del proceso. Si la base de datos no está
    disponible o el advisory lock no se obtiene a tiempo, termina con
    código distinto de cero y **nunca abre el puerto**.
    """
    try:
        asyncio.run(_prepare(settings))
    except MigrationLockTimeoutError as exc:
        logger.error("No se pudieron aplicar las migraciones: %s", exc)
        return 1
    except DatabaseUnavailableError as exc:
        logger.error("PostgreSQL no está disponible: %s", exc)
        return 1
    except Exception:  # noqa: BLE001 - fallo inesperado en preparación: nunca servir
        logger.exception("Fallo inesperado en la fase de preparación; no se abre el puerto")
        return 1

    logger.info(
        "Preparación completa (migraciones aplicadas, credenciales de "
        "melora_owner descartadas); iniciando Uvicorn en %s:%s",
        settings.api_host,
        settings.api_port,
    )
    uvicorn.run(
        "melora.interfaces.http.app:create_app",
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
    )
    return 0


async def _prepare(settings: Settings) -> None:
    """Paso 1 de ADR-0010 §3.3.1: migrar bajo advisory lock como `melora_owner`."""
    try:
        await apply_migrations()
    except MigrationLockTimeoutError:
        raise
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc
    # Las credenciales de `melora_owner` solo viven en el motor efímero que
    # `apply_migrations()` crea y cierra internamente (vía `env.py`); no hay
    # nada que descartar explícitamente aquí porque nunca salieron de ese
    # ámbito.
