"""Almacén de las búsquedas recientes (M7 S19, migración `0019`, D-148).

Recibe una conexión y no la abre: `record_recent` hace el upsert y la poda y
deja el `COMMIT` al llamador, así que ambos pasos van en su transacción.

`query` es dato privado: este módulo no registra nada y los errores no lo
incluyen.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.normalization import normalize_v1
from melora.search.query_text import is_acceptable_search_text

MAX_RECENT_SEARCHES = 10
MAX_QUERY_LENGTH = 200


@dataclass(frozen=True, slots=True)
class RecentSearch:
    id: uuid.UUID
    query: str


# `clock_timestamp()` y no `now()`: `now()` es el inicio de la transacción, y
# dos búsquedas en la misma transacción empatarían en el orden.
_UPSERT = text(
    "INSERT INTO recent_search (id, user_id, query, query_key, searched_at) "
    "VALUES (:id, :user_id, :query, immutable_unaccent(:key), clock_timestamp()) "
    "ON CONFLICT (user_id, query_key) DO UPDATE "
    "SET query = EXCLUDED.query, searched_at = EXCLUDED.searched_at"
)

_PRUNE = text(
    "DELETE FROM recent_search WHERE user_id = :user_id AND id NOT IN ("
    "  SELECT id FROM recent_search WHERE user_id = :user_id "
    "  ORDER BY searched_at DESC, id DESC LIMIT :max_items)"
)

_LIST = text(
    "SELECT id, query FROM recent_search WHERE user_id = :user_id "
    "ORDER BY searched_at DESC, id DESC LIMIT :max_items"
)


def _validated(query: str) -> tuple[str, str]:
    """Devuelve `(texto recortado, clave normalizada)` o lanza `ValueError`.

    El llamador ya valida 1 a 200; se repite aquí como defensa. El mensaje no
    cita el texto.
    """
    trimmed = query.strip()
    if not 1 <= len(trimmed) <= MAX_QUERY_LENGTH:
        raise ValueError("la búsqueda debe tener entre 1 y 200 caracteres")
    if not is_acceptable_search_text(trimmed):
        raise ValueError("la búsqueda lleva caracteres de control o su clave es demasiado larga")
    key = normalize_v1(trimmed)
    if not key:
        raise ValueError("la búsqueda no tiene contenido tras normalizarla")
    return trimmed, key


async def list_recent(connection: AsyncConnection, user_id: uuid.UUID) -> list[RecentSearch]:
    result = await connection.execute(
        _LIST, {"user_id": user_id, "max_items": MAX_RECENT_SEARCHES}
    )
    return [RecentSearch(id=row.id, query=row.query) for row in result]


async def record_recent(
    connection: AsyncConnection, user_id: uuid.UUID, query: str
) -> list[RecentSearch]:
    trimmed, key = _validated(query)
    await connection.execute(
        _UPSERT,
        {"id": uuid.uuid4(), "user_id": user_id, "query": trimmed, "key": key},
    )
    await connection.execute(_PRUNE, {"user_id": user_id, "max_items": MAX_RECENT_SEARCHES})
    return await list_recent(connection, user_id)


async def remove_recent(
    connection: AsyncConnection, user_id: uuid.UUID, search_id: uuid.UUID
) -> None:
    """Borra solo si es del usuario; no dice si existía."""
    await connection.execute(
        text("DELETE FROM recent_search WHERE id = :id AND user_id = :user_id"),
        {"id": search_id, "user_id": user_id},
    )


async def clear_recent(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    await connection.execute(
        text("DELETE FROM recent_search WHERE user_id = :user_id"), {"user_id": user_id}
    )
