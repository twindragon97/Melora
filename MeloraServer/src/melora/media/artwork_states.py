"""Estado de red de unas carátulas, resuelto por el alias (M27 spec §1.6, §2.2).

Dato **compartido** del catálogo: la consulta no recibe ni lee nada de ningún
usuario. Un id desconocido no aparece en el resultado; quien llama decide qué
hacer con él (spec §1.8, L1: lo trata como `pending`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_models import ArtworkState
from melora.platform.errors import DatabaseUnavailableError

WireArtworkState = Literal["available", "pending", "unavailable"]

#: Tabla de spec §2.2. `failed` y `missing` son `pending` en la red.
_WIRE_STATE_BY_INTERNAL_STATE: Final[dict[str, WireArtworkState]] = {
    ArtworkState.AVAILABLE: "available",
    ArtworkState.PENDING: "pending",
    ArtworkState.FAILED: "pending",
    ArtworkState.MISSING: "pending",
    ArtworkState.PERMANENTLY_UNAVAILABLE: "unavailable",
}

# El alias se sigue un salto: la compresión de caminos (spec §1.5, paso 3)
# garantiza que basta. El estado y el BlurHash son los de la superviviente.
_SELECT_STATES_SQL = text(
    "SELECT a.id, s.state, s.blurhash, s.evicted_at IS NOT NULL AS is_evicted "
    "FROM artwork a JOIN artwork s ON s.id = COALESCE(a.merged_into_id, a.id) "
    "WHERE a.id IN :artwork_ids"
).bindparams(bindparam("artwork_ids", expanding=True))


@dataclass(frozen=True)
class ArtworkWireStatus:
    state: WireArtworkState
    blurhash: str | None


def wire_status(internal_state: str, *, is_evicted: bool, blurhash: str | None) -> ArtworkWireStatus:
    """Una fila desalojada es `pending` aunque su estado interno siga en `available`."""
    if is_evicted:
        return ArtworkWireStatus(state="pending", blurhash=blurhash)
    return ArtworkWireStatus(
        state=_WIRE_STATE_BY_INTERNAL_STATE.get(internal_state, "pending"), blurhash=blurhash
    )


class ArtworkStates:
    """Consulta de solo lectura con el motor de `melora_app`."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def resolve(self, artwork_ids: Sequence[UUID]) -> dict[UUID, ArtworkWireStatus]:
        if not artwork_ids:
            return {}
        try:
            async with self._engine.connect() as connection:
                rows = (
                    await connection.execute(_SELECT_STATES_SQL, {"artwork_ids": list(artwork_ids)})
                ).all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar las carátulas: la base de datos no respondió."
            ) from exc
        return {
            row[0]: wire_status(row[1], is_evicted=row[3], blurhash=row[2]) for row in rows
        }
