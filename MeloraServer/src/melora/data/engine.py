"""Motor asíncrono de SQLAlchemy para el rol `melora_app`.

El rol `melora_owner` (migraciones) y `melora_worker` construyen su propio
motor efímero donde lo necesitan (`data/migrate.py`,
`data/schema_version.py`); no comparten este módulo porque viven fuera del
ciclo de vida de la aplicación HTTP.

Nada usa todavía este módulo (`create_app_engine`, `create_session_factory`,
`probe_connection`): M1 no tiene casos de uso que necesiten sesión de base
de datos desde `api`. Se deja escrito para el siguiente milestone en vez de
borrarlo; deuda registrada, no código muerto por descuido.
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
