"""Lectura consistente con versión: la transacción de las rutas de lectura de
«mis descargas» (ADR-0027 §4).

`versioned_read` es el único sitio que abre esa transacción. La restricción de
PostgreSQL de que `SET TRANSACTION` sea la primera sentencia queda encerrada
aquí, y la versión se lee antes que el estado: si algo cambia después, la
versión que ve el cliente es menor o igual que la del estado que recibió y el
siguiente sondeo lo recupera, nunca al revés.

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
async def versioned_read(
    engine: AsyncEngine, *, user_id: uuid.UUID
) -> AsyncIterator[tuple[AsyncConnection, int]]:
    """Abre una transacción `REPEATABLE READ, READ ONLY`, lee la versión del
    usuario y entrega `(connection, version)` para que el llamador lea el
    estado en esa misma foto. Los errores de SQLAlchemy suben sin traducir.
    """
    async with engine.begin() as connection:
        await connection.execute(_CONSISTENT_READ_SQL)
        version = await read_download_version(connection, user_id=user_id)
        yield connection, version
