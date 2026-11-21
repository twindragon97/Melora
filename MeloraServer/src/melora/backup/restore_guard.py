"""Comprobar que `api` y `worker` estan parados antes de restaurar (M25 P3-3, ADR-0044 P3).

`pg_restore --clean` sobre una base con la aplicacion conectada la deja a mitad de camino bajo los pies de
quien escribe. La exigencia de «servicios parados» era una frase; aqui es una consulta.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.config import Settings

_COUNT_APPLICATION_CONNECTIONS = text(
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND usename = ANY(:roles) AND pid <> pg_backend_pid()"
)


def application_role_names(settings: Settings) -> list[str]:
    return [settings.db_app.user, settings.db_worker.user]


async def count_application_connections(engine: AsyncEngine, settings: Settings) -> int:
    """Conexiones de los roles de `api` y `worker` a esta base, sin contar la propia."""
    async with engine.connect() as connection:
        result = await connection.execute(_COUNT_APPLICATION_CONNECTIONS, {"roles": application_role_names(settings)})
        return int(result.scalar_one())
