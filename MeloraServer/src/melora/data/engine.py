"""Motor asíncrono de SQLAlchemy para el rol `melora_app`.

El rol `melora_owner` (migraciones) construye su propio motor efímero
(`data/migrate.py`) y `data/schema_version.py` el suyo para `melora_worker`;
`create_worker_engine` es el motor del bucle del worker.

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
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings


WORKER_SERVER_SETTINGS = {
    "statement_timeout": "30000",
    "idle_in_transaction_session_timeout": "10000",
}


def create_app_engine(settings: Settings) -> AsyncEngine:
    """Crea el motor asíncrono que usa `api` mientras sirve tráfico.

    `READ COMMITTED` se fija **explícitamente** aunque sea el valor por defecto
    de PostgreSQL. No es ceremonia: la rotación de refresh depende de que cada
    sentencia tome su propia instantánea y de que un `UPDATE` bloqueado
    reevalúe la fila al desbloquearse (`identity/refresh.py`, `_grace_rotate`).
    Bajo `REPEATABLE READ`, el perdedor de una rotación concurrente recibiría
    un fallo de serialización en vez de rotar, y un reintento honesto acabaría
    en error. Heredarlo de la configuración del servidor dejaba esa corrección
    a merced de un `default_transaction_isolation` en `postgresql.conf` que
    nadie de este proyecto controla. Señalado en la auditoría de M4.
    """
    return create_async_engine(
        settings.app_database_url,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        # Los parametros de las sentencias del api son datos personales y
        # SQLAlchemy los pega al `str()` de cualquier fallo (CR-F1 de M5b).
        hide_parameters=True,
    )


def create_worker_engine(settings: Settings) -> AsyncEngine:
    """Crea el motor del worker (rol `melora_worker`, ADR-0004 §7.1).

    Sin pool (`NullPool`): el worker usa la base de datos una vez por intervalo
    de mantenimiento, y una conexión de pool ociosa durante una hora es una
    conexión que un reinicio o un corte de red deja muerta justo cuando hace
    falta. Abrir una nueva por ejecución es barato a esta cadencia.

    Los límites de tiempo del rol (ADR-0028 §2.7) se fijan aquí además de en
    `01-init-roles.sh`: `melora_owner` no puede hacer `ALTER ROLE` en una
    migración, y el script de inicialización no vuelve a ejecutarse en un
    volumen ya creado. Los valores de `server_settings` van en milisegundos y
    como texto, que es lo que asyncpg manda en el arranque de la conexión.
    """
    return create_async_engine(
        settings.worker_database_url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"server_settings": WORKER_SERVER_SETTINGS},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def probe_connection(engine: AsyncEngine) -> AsyncIterator[None]:
    """Abre y cierra una conexión de prueba; propaga cualquier fallo de conexión."""
    async with engine.connect():
        yield
