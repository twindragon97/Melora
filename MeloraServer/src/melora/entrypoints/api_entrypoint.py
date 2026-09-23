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
import os
from dataclasses import replace

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from melora.data.migrate import apply_migrations
from melora.platform.config import DatabaseRoleCredentials, Settings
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

    serving_settings = _without_owner_credentials(settings)
    logger.info(
        "Preparación completa (migraciones aplicadas, credenciales de "
        "melora_owner descartadas); iniciando Uvicorn en %s:%s",
        serving_settings.api_host,
        serving_settings.api_port,
    )
    uvicorn.run(
        "melora.interfaces.http.app:create_app",
        factory=True,
        host=serving_settings.api_host,
        port=serving_settings.api_port,
        log_level=serving_settings.log_level.lower(),
    )
    return 0


def _without_owner_credentials(settings: Settings) -> Settings:
    """Descarta la contraseña de `melora_owner` antes de servir.

    ADR-0010 §3.3.1 paso 1 lo exige y el log lo anunciaba, pero no ocurría:
    la contraseña seguía en `os.environ` y dentro de `Settings` durante toda
    la vida del proceso expuesto a la red. Cualquier lectura del entorno
    —un volcado de excepción con locals, `/proc/self/environ` tras un fallo
    grave— entregaba la credencial del propietario del esquema, que es justo
    la que puede alterar tablas y desactivar disparadores.
    """
    os.environ.pop("MELORA_DB_OWNER_PASSWORD", None)
    return replace(
        settings,
        db_owner=DatabaseRoleCredentials(user=settings.db_owner.user, password=None),
    )


async def _prepare(settings: Settings) -> None:
    """Paso 1 de ADR-0010 §3.3.1: migrar bajo advisory lock como `melora_owner`."""
    try:
        await apply_migrations()
    except MigrationLockTimeoutError:
        raise
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc
