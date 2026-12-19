"""Demanda sin usuario de grafo de ListenBrainz para los vecinos del pool de un turno de generación.

El evaluador de readiness pide el grafo de las semillas; sin esto ListenBrainz sólo tendría datos del entorno
inmediato. Se deja pendiente la fila de cada vecino con MBID y se toca `last_used_at` para que el lector la reclame
(sólo atiende filas usadas dentro de su ventana de demanda). Nada de lo escrito dice qué usuario lo pidió.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.listenbrainz.mbid_map import lock_artist_keys, request_artist_rows

#: Cuántos vecinos del pool (los primeros, que llegan ordenados por puntuación) piden grafo en un turno.
NEIGHBOUR_DEMAND_LIMIT = 30

# Paso opcional del turno: si otra transacción retiene las filas, falla pronto en vez de retrasar el turno.
_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
# Truncado al día, como el evaluador: el LRU de la purga no necesita más y sólo escribe cuando cambia el día.
# Sólo las filas de ListenBrainz: las de Last.fm de esos vecinos no las pide nadie aquí.
_TOUCH = text(
    "UPDATE graph_artist SET last_used_at = date_trunc('day', CAST(:now AS timestamptz)) "
    "WHERE provider = 'listenbrainz' AND artist_key = ANY(CAST(:keys AS text[])) "
    "AND last_used_at < date_trunc('day', CAST(:now AS timestamptz))"
)


class PostgresGraphDemandStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def request_neighbours(self, pool: Sequence[tuple[str, str]], *, now: datetime | None = None) -> int:
        """Pide el grafo de los primeros vecinos del pool `(clave, nombre)`; devuelve cuántos tenían MBID.

        Se cortan los 30 primeros del pool, con o sin MBID, y después se resuelve el MBID de cada uno.
        """
        names = dict(sorted(pool[:NEIGHBOUR_DEMAND_LIMIT]))
        if not names:
            return 0
        moment = now or datetime.now(UTC)
        async with self._engine.begin() as connection:
            keys = sorted(names)
            await connection.execute(_SET_LOCK_TIMEOUT)
            # Primera sentencia sobre `graph_artist`: el mismo orden que el evaluador de readiness.
            await lock_artist_keys(connection, keys)
            requested = await request_artist_rows(connection, names)
            await connection.execute(_TOUCH, {"keys": keys, "now": moment})
        return requested
