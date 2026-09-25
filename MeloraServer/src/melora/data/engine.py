"""Motor asíncrono de SQLAlchemy para el rol `melora_app`.

El rol `melora_owner` (migraciones) y `melora_worker` construyen su propio
motor efímero donde lo necesitan (`data/migrate.py`,
`data/schema_version.py`); no comparten este módulo porque viven fuera del
ciclo de vida de la aplicación HTTP.

`create_app_engine` lo usa `identity/bootstrap.py` (M3): el bootstrap del
Owner corre como `melora_app`, igual que `api` en servicio, así que
comparte el mismo motor en vez de construir uno efímero como hacen
`data/migrate.py` y `data/schema_version.py` para sus roles propios.
`create_session_factory` y `probe_connection` siguen sin consumidor hasta
que exista un caso de uso de `api` en servicio que necesite sesión de base
de datos; se dejan escritos en vez de borrarlos, deuda registrada.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from melora.platform.config import Settings


def create_app_engine(settings: Settings) -> AsyncEngine:
    """Crea el motor asíncrono que usa `api` mientras sirve tráfico."""
    return create_async_engine(settings.app_database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def probe_connection(engine: AsyncEngine) -> AsyncIterator[None]:
    """Abre y cierra una conexión de prueba; propaga cualquier fallo de conexión."""
    async with engine.connect():
        yield
