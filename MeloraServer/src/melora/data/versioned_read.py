"""Lectura consistente con versión: la transacción de las rutas de lectura de
«mis descargas» (ADR-0027 §4).

`consistent_read` es el único sitio que abre esa transacción (`versioned_read` y
las lecturas de la cola del admin la usan). La restricción de
PostgreSQL de que `SET TRANSACTION` sea la primera sentencia queda encerrada
aquí. Con `REPEATABLE READ`, la versión y el estado salen de la misma foto (la
que toma la lectura de la versión), así que cuadran exactamente. Leer la versión
primero sólo es la red si alguien quitara el aislamiento: entonces la versión
quedaría por debajo del estado y el siguiente sondeo lo recuperaría, nunca al
revés.

Dentro del bloque sólo caben lecturas de estado de descarga en la base:
- **nada de E/S externa** (proveedor, metadatos de otro servicio): retiene una
  conexión del pool mientras dure;
- **nada de `SELECT … FOR SHARE/UPDATE`**: la transacción es `READ ONLY` y
  PostgreSQL lo rechaza, así que la lectura de playlist con `FOR SHARE` va
  fuera, antes (spec m19 §1.2).

Vive en `data/` y por eso lee `user_download_version` con su propia consulta en
vez de importar `acquisition/` (la dependencia va de `acquisition` a `data`).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

# REPEATABLE READ da una sola foto a la versión y a las lecturas de estado.
_CONSISTENT_READ_SQL = text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

_READ_DOWNLOAD_VERSION_SQL = text(
    "SELECT version FROM user_download_version WHERE user_id = :user_id"
)


async def read_download_version(connection: AsyncConnection, *, user_id: uuid.UUID) -> int:
    """La versión de "mis descargas" de este usuario.

    Sin fila devuelve 0: el disparador de alta la crea, así que no debería
    pasar, pero 0 es "nada ha cambiado nunca" y no rompe al cliente.
    """
    result = await connection.execute(_READ_DOWNLOAD_VERSION_SQL, {"user_id": user_id})
    version = result.scalar_one_or_none()
    return 0 if version is None else int(version)


@asynccontextmanager
async def consistent_read(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """Abre una transacción `REPEATABLE READ, READ ONLY` y entrega su conexión.
    `SET TRANSACTION` es la primera sentencia, como exige PostgreSQL."""
    async with engine.begin() as connection:
        await connection.execute(_CONSISTENT_READ_SQL)
        yield connection


@asynccontextmanager
async def versioned_read(
    engine: AsyncEngine, *, user_id: uuid.UUID
) -> AsyncIterator[tuple[AsyncConnection, int]]:
    """Abre una transacción `REPEATABLE READ, READ ONLY`, lee la versión del
    usuario y entrega `(connection, version)` para que el llamador lea el
    estado en esa misma foto. Los errores de SQLAlchemy suben sin traducir.
    """
    async with consistent_read(engine) as connection:
        version = await read_download_version(connection, user_id=user_id)
        yield connection, version


_READ_DOWNLOAD_VERSIONS_SQL = text(
    "SELECT user_id, version FROM user_download_version WHERE user_id = ANY(:user_ids)"
)


async def read_download_versions(
    engine: AsyncEngine, *, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """La versión de cada usuario de la lista en una sola consulta (hub de
    tiempo real, spec m19 §1.5). Un usuario sin fila no aparece en el mapa."""
    if not user_ids:
        return {}
    async with engine.connect() as connection:
        result = await connection.execute(_READ_DOWNLOAD_VERSIONS_SQL, {"user_ids": user_ids})
        return {row.user_id: int(row.version) for row in result}
