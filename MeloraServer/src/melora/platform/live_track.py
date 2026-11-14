"""Resolver la pista viva **bloqueándola** (M24d S5, spec m24d §4.6).

`resolve_live_track_id` (acquisition/store.py) es un `SELECT` normal: no espera al `FOR UPDATE` que
`catalog_merge_tracks` toma sobre las dos pistas, así que una ruta puede obtener A mientras el merge aún no ha
confirmado y luego escribir sobre A, que ya no existe para el catálogo. Sin error: solo un «me gusta» que no aparece.

Aquí se lee con `FOR KEY SHARE`: espera al merge y, en READ COMMITTED, **relee** la fila ya fusionada, así que el
llamante recibe B. El bloqueo dura hasta el final de la transacción del llamante, que es lo que impide que un merge
empiece entre la resolución y la escritura. Por eso debe llamarse **en la misma transacción** que la escritura.

Vive en `platform/` porque lo usan `library`, `lastfm` y `matching` (y `personalization` solo de forma indirecta, vía
`append_item`), y `personalization` no puede importar `acquisition`. No importa ningún dominio.

Depende del grant `UPDATE (artwork_id)` sobre `track` (0039/0047): PostgreSQL exige `UPDATE` en alguna columna para
bloquear filas, y lo vigila `tests/integration/test_privileged_write_invariants.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.errors import DatabaseUnavailableError

# 0071 comprime las cadenas a un salto; el techo solo protege de un dato corrupto (un ciclo).
_MAX_MERGE_HOPS = 20

# Sin tope, un merge colgado dejaria **toda** escritura de oyente sobre esas pistas esperando, con su conexion del
# pool retenida (el motor del `api` no pone `statement_timeout`). Un merge sano retiene el bloqueo milisegundos,
# asi que 2 s solo vence ante un merge atascado. Vence como `55P03` (un `DBAPIError`, que todos los llamantes ya
# tratan como fallo transitorio de base: 503 en las rutas). No se traduce a otro tipo porque `matching/service.py`
# captura solo `SQLAlchemyError`. `SET LOCAL` dura lo que la transaccion del llamante.
_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '2s'")

# `ORDER BY id`: orden de bloqueo estable entre lotes solapados.
_LOCK_TRACKS = text(
    "SELECT id, merged_into_id FROM track WHERE id = ANY(:ids) ORDER BY id FOR KEY SHARE"
)


async def lock_live_track_ids(
    connection: AsyncConnection, track_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Pedido -> vigente, con la fila vigente bloqueada `FOR KEY SHARE`.

    Un id inexistente se devuelve tal cual (quien escribe decide qué hacer; la FK fallaría). Una consulta por
    nivel de salto, no por id.
    """
    current = {track_id: track_id for track_id in track_ids}
    pending = set(current)
    if pending:
        await connection.execute(_SET_LOCK_TIMEOUT)
    for _ in range(_MAX_MERGE_HOPS):
        if not pending:
            return current
        rows = await connection.execute(
            _LOCK_TRACKS, {"ids": list({current[origin] for origin in pending})}
        )
        merged_into = {row.id: row.merged_into_id for row in rows}
        still_pending: set[uuid.UUID] = set()
        for origin in pending:
            next_id = merged_into.get(current[origin])
            if next_id is None:
                continue
            current[origin] = next_id
            still_pending.add(origin)
        pending = still_pending
    raise DatabaseUnavailableError(
        f"La cadena de merged_into_id no termina dentro de {_MAX_MERGE_HOPS} saltos; posible dato corrupto."
    )


async def lock_live_track_id(connection: AsyncConnection, track_id: uuid.UUID) -> uuid.UUID:
    """`lock_live_track_ids` para una sola pista."""
    return (await lock_live_track_ids(connection, [track_id]))[track_id]
