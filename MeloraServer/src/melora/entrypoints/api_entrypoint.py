"""`melora api`: fase de preparación sin socket, después Uvicorn.

Implementa los pasos 1, 2 y 6 de ADR-0010 §3.3.1:

1. Conectar como `melora_owner`, tomar el advisory lock de la clave 1,
   aplicar migraciones, liberar el lock y descartar las credenciales de
   `melora_owner`.
2. Bootstrap del Owner (ADR-0006 §7), con el rol `melora_app`, bajo el
   advisory lock de la clave 2. Si no hay Owner activo y faltan o son
   inválidas las variables `MELORA_OWNER_*`, la preparación falla y el
   puerto no se abre.
6. Solo entonces lanzar Uvicorn, que sirve como `melora_app`.

Los pasos 3-5 (compuerta de restauración D-86) no existen todavía: son M25.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from melora.data.migrate import apply_migrations
from melora.identity.bootstrap import bootstrap_owner
from melora.platform.config import (
    OWNER_PASSWORD_ENV,
    DatabaseRoleCredentials,
    Settings,
    discard_env_variable,
)
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError, MigrationLockTimeoutError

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
    except ConfigurationError as exc:
        # Bootstrap del Owner con configuración ausente o inválida (M3 §4.2,
        # tercer camino): el mensaje dice qué variable falta o por qué es
        # inválida, nunca el valor de una contraseña.
        logger.error("No se pudo completar el arranque: %s", exc)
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
        # `proxy_headers` es `True` por defecto en Uvicorn: con eso, su
        # `ProxyHeadersMiddleware` reescribe `scope["client"]` a partir de
        # `X-Forwarded-For` cuando el origen encaja con `forwarded_allow_ips`
        # (por defecto, loopback). `rate_limit.py` documenta como decisión
        # deliberada que el límite de peticiones no lee esa cabecera; sin
        # este `False` explícito, esa decisión la sostenía un valor por
        # defecto de una dependencia, no el código (revisión de seguridad de
        # M2, A3: demostrado reescribiendo `scope["client"]` con
        # `FORWARDED_ALLOW_IPS='*'`, una variable de entorno, sin tocar
        # código de Melora). La confianza en un proxy inverso se decide en
        # M26, con configuración explícita del despliegue, no antes.
        proxy_headers=False,
        # Quita la cabecera `Server: uvicorn` de toda respuesta (revisión de
        # seguridad de M2, A6): no aporta nada a un cliente legítimo y sí le
        # regala a un atacante el software y la familia de versión del
        # servidor sin que tenga que preguntar.
        server_header=False,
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
    """Pasos 1 y 2 de ADR-0010 §3.3.1: migrar y arrancar el bootstrap del Owner.

    `ConfigurationError` del bootstrap (variables ausentes o inválidas) se
    deja propagar tal cual hasta `run()`, que la trata como arranque fallido
    sin disfrazarla de base de datos inalcanzable.
    """
    try:
        await apply_migrations()
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc

    try:
        await bootstrap_owner(settings)
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc
