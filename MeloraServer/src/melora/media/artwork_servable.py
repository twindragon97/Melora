"""Lectura de la carátula que sirve la ruta de bytes (M27 spec §1.7).

Dato compartido del catálogo: no recibe ni lee nada de ningún usuario. Sigue el alias
**un salto** (`merged_into_id`) y devuelve además si la superviviente es a su vez un
alias, que la compresión de caminos (§1.5, paso 3) debería impedir: si ocurre, quien
llama no debe servirla (L5).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.errors import DatabaseUnavailableError

_SELECT_SERVABLE_SQL = text(
    "SELECT s.id, s.state, s.content_hash, s.evicted_at IS NOT NULL AS is_evicted, "
    "s.merged_into_id IS NOT NULL AS survivor_is_alias "
    "FROM artwork a JOIN artwork s ON s.id = COALESCE(a.merged_into_id, a.id) "
    "WHERE a.id = :artwork_id"
)

# Misma semántica que el desalojo del janitor, pero con `last_accessed_at > evicted_at`
# (una micro-diferencia, porque `now()` es el mismo dentro de la sentencia): alguien acaba de
# pedirla, así que el paso de fondo la puede reclamar sin esperar a otra petición.
_MARK_ORIGINAL_MISSING_SQL = text(
    """
    UPDATE artwork SET state = 'pending', content_hash = NULL, evicted_at = now(),
        last_accessed_at = now() + interval '1 microsecond',
        fetch_attempts = 0, next_attempt_at = NULL, fetch_claimed_until = NULL
    WHERE id = :artwork_id AND state = 'available' AND content_hash = :content_hash
    """
)


@dataclass(frozen=True)
class ServableArtwork:
    survivor_id: UUID
    internal_state: str
    content_hash: str | None
    is_evicted: bool
    survivor_is_alias: bool


class ServableArtworkReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def mark_original_missing(self, artwork_id: UUID, content_hash: str) -> bool:
        """Devuelve a `pending` una fila `available` cuyo original no está en disco.

        Idempotente y segura con peticiones simultáneas: el `UPDATE` condicional sólo cambia
        la fila una vez. `True` si esta llamada hizo la transición.
        """
        try:
            async with self._engine.begin() as connection:
                result = await connection.execute(
                    _MARK_ORIGINAL_MISSING_SQL,
                    {"artwork_id": artwork_id, "content_hash": content_hash},
                )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo corregir la carátula: la base de datos no respondió."
            ) from exc
        return result.rowcount == 1

    async def find(self, artwork_id: UUID) -> ServableArtwork | None:
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_SERVABLE_SQL, {"artwork_id": artwork_id})
                ).first()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la carátula: la base de datos no respondió."
            ) from exc
        if row is None:
            return None
        return ServableArtwork(
            survivor_id=row[0],
            internal_state=row[1],
            content_hash=row[2],
            is_evicted=row[3],
            survivor_is_alias=row[4],
        )
