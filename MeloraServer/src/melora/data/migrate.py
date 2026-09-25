"""Aplicación de migraciones y concesión de lectura de `alembic_version`.

Dos consumidores:
- `entrypoints/api_entrypoint.py` llama a `apply_migrations()` en la fase de
  preparación (ADR-0010 §3.3.1, paso 1), como rol `melora_owner`.
- `migrations/env.py` llama a `grant_alembic_version_read()` justo después de
  aplicar las revisiones, dentro de la misma transacción con el advisory
  lock tomado.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.config import Settings
from melora.platform.errors import ConfigurationError

# Identificador de PostgreSQL sin comillas: nada que pueda cerrar el
# entrecomillado de un `GRANT` y colar SQL detrás.
_VALID_ROLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")

_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def _build_alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS_DIR))
    return config


async def apply_migrations() -> None:
    """Aplica las migraciones pendientes hasta `head`.

    Delega en Alembic, cuyo `env.py` construye su propio motor a partir de
    `melora.platform.config.load_settings()` (rol `melora_owner`), toma el
    advisory lock de la clave 1 y concede a `melora_app`/`melora_worker` la
    lectura de `alembic_version`. Se ejecuta en un hilo aparte porque
    Alembic abre su propio bucle de eventos (`asyncio.run`) y esta función
    puede invocarse desde uno ya en marcha (la fase de preparación de
    `melora api`).
    """
    config = _build_alembic_config()
    await asyncio.to_thread(command.upgrade, config, "head")


async def downgrade_to(revision: str) -> None:
    """Revierte hasta `revision` (por ejemplo, `"base"` o `"-1"`).

    Sin consumidor en producción: `melora api` solo migra hacia `head`
    (`apply_migrations`). Existe para que `downgrade()` de cada migración se
    ejecute de verdad en algún sitio (revisión de código de M3, A7 punto 4:
    antes ningún `downgrade()`, ni siquiera el de `0001`, corría nunca), y
    porque revertir una migración en producción es una operación real que
    alguna vez hará falta invocar a mano.
    """
    config = _build_alembic_config()
    await asyncio.to_thread(command.downgrade, config, revision)


def validate_role_name(role: str) -> str:
    """Valida un nombre de rol de PostgreSQL antes de interpolarlo en un `GRANT`.

    Compartida por `grant_alembic_version_read` y por cada migración que
    concede sus propios permisos (M3 en adelante, `migrations/versions/`):
    el nombre sale de la configuración del proceso y acaba dentro de SQL
    ejecutado como `melora_owner`, el único rol que puede alterar tablas y
    disparadores. Un identificador con comillas o punto y coma ejecutaría
    SQL arbitrario con ese rol.
    """
    if not _VALID_ROLE_NAME.fullmatch(role):
        raise ConfigurationError(
            f"Nombre de rol de PostgreSQL no válido: {role!r}. Solo se "
            "admiten letras, dígitos, guion bajo y `$`, empezando por "
            "letra o guion bajo."
        )
    return role


async def grant_alembic_version_read(connection: AsyncConnection, settings: Settings) -> None:
    """Concede a `melora_app` y `melora_worker` lectura de `alembic_version`.

    No es una tabla de datos de dominio: es metadato de esquema. El worker
    debe poder leerla con su propio rol para el chequeo de arranque de
    ADR-0010 §3.3.2 sin usar nunca credenciales de `melora_owner`, y sin que
    `api` en servicio necesite privilegios de propietario. `GRANT` es
    idempotente: repetirlo no cambia nada.
    """
    for role in (settings.db_app.user, settings.db_worker.user):
        validate_role_name(role)
        await connection.execute(text(f'GRANT SELECT ON alembic_version TO "{role}"'))
