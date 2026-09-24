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
from dataclasses import replace

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from melora.data.migrate import apply_migrations
from melora.platform.config import (
    OWNER_PASSWORD_ENV,
    DatabaseRoleCredentials,
    Settings,
    discard_env_variable,
)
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
    la vida del proceso expuesto a la red. Cualquier lectura **desde Python**
    después de la preparación —`os.environ`, una llamada a `load_settings()`,
    un `repr` de `Settings` (ver `platform/config.py`, S5)— entregaba la
    credencial del propietario del esquema, que es justo la que puede alterar
    tablas y desactivar disparadores.

    Lo que este descarte garantiza es exactamente eso: ninguna lectura desde
    Python vuelve a ver la contraseña. **No** cierra la vía de
    `/proc/<pid>/environ` (re-auditoría de seguridad, S4): `os.environ.pop`
    llama a `unsetenv`, que reordena el array `environ` del proceso pero no
    borra la cadena original de la región de memoria que `/proc/<pid>/environ`
    lee directamente — comprobado en el contenedor `api` vivo, con el
    descarte ya hecho, la contraseña seguía legible ahí. Cerrar esa vía exige
    otro mecanismo (un fichero de secreto montado y borrado, del estilo
    `MELORA_DB_OWNER_PASSWORD_FILE`) que no está en el alcance de M1; queda
    como deuda registrada, no como algo que este descarte ya resuelve.

    Usa `discard_env_variable` en vez de un `os.environ.pop` directo: un pop
    normal no sobrevive a una llamada posterior a `load_settings()`, que
    recarga `.env` con `setdefault` y reinyecta la misma contraseña que se
    acababa de descartar (F5 de la revisión de M1).
    """
    discard_env_variable(OWNER_PASSWORD_ENV)
    return replace(
        settings,
        db_owner=DatabaseRoleCredentials(user=settings.db_owner.user, password=None),
    )


async def _prepare(settings: Settings) -> None:
    """Paso 1 de ADR-0010 §3.3.1: migrar bajo advisory lock como `melora_owner`."""
    try:
        await apply_migrations()
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc
