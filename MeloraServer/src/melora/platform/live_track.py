"""Resolver la pista viva **bloqueándola** (M24d S5, spec m24d §4.6).

`resolve_live_track_id` (acquisition/store.py) es un `SELECT` normal: no espera al `FOR UPDATE` que
`catalog_merge_tracks` toma sobre las dos pistas, así que una ruta puede obtener A mientras el merge aún no ha
confirmado y luego escribir sobre A, que ya no existe para el catálogo. Sin error: solo un «me gusta» que no aparece.

Aquí se lee con `FOR KEY SHARE`: espera al merge y, en READ COMMITTED, **relee** la fila ya fusionada, así que el
llamante recibe B. El bloqueo dura hasta el final de la transacción del llamante, que es lo que impide que un merge
empiece entre la resolución y la escritura. Por eso debe llamarse **en la misma transacción** que la escritura.

Vive en `platform/` porque lo usan `library`, `lastfm`, `matching` y `personalization` (`mix_save` lo importa
directamente), y `personalization` no puede importar `acquisition`. No importa ningún dominio.

Depende del grant `UPDATE (artwork_id)` sobre `track` (0039/0047): PostgreSQL exige `UPDATE` en alguna columna para
bloquear filas, y lo vigila `tests/integration/test_privileged_write_invariants.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sqlalchemy.exc import DBAPIError

from melora.data.advisory_lock import is_deadlock_detected, is_lock_timeout
from melora.platform.errors import DatabaseUnavailableError


class TracksBusyError(DatabaseUnavailableError):
    """La base no pudo bloquear las pistas: vence el tope de espera (`55P03`) o hay un interbloqueo (`40P01`).

    Solo se traduce, nunca se reintenta: un `40P01` aborta la transacción entera, así que el reintento le toca al
    dueño de la transacción.
    """


# 0071 comprime las cadenas a un salto; el techo solo protege de un dato corrupto (un ciclo).
_MAX_MERGE_HOPS = 20

# Sin tope, un merge colgado dejaria **toda** escritura de oyente sobre esas pistas esperando, con su conexion del
# pool retenida (el motor del `api` no pone `statement_timeout`). Un merge sano retiene el bloqueo milisegundos,
# asi que 2 s solo vence ante un merge atascado. El vencimiento llega como `55P03` y un interbloqueo como `40P01`;
# los dos se traducen a `TracksBusyError`, subtipo de
# `DatabaseUnavailableError`: las rutas ya lo responden como 503 con `Retry-After`, y `lastfm/loved_sync_runner`
# lo distingue de «base caida» (su `_DATABASE_DOWN` no incluye un `DBAPIError` pelado, que tiraria el turno de todos
# los usuarios por el tope de uno).
_TIMEOUT_QUERY = text(
    "WITH previous AS (SELECT current_setting('lock_timeout') AS value) "
    "SELECT previous.value AS previous_value, set_config('lock_timeout', '2s', true) FROM previous"
)
# Restaurar el GUC no suelta los bloqueos ya tomados; solo evita que el tope de 2 s acote lo que el llamante haga
# despues en la misma transaccion (p. ej. el `FOR UPDATE` de `acquisition/store.find_live_job`, que espera a proposito).
_RESTORE_TIMEOUT = text("SELECT set_config('lock_timeout', :previous, true)")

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
    if not pending:
        return current
    previous_timeout = (await connection.execute(_TIMEOUT_QUERY)).one().previous_value
    for _ in range(_MAX_MERGE_HOPS):
        if not pending:
            await connection.execute(_RESTORE_TIMEOUT, {"previous": previous_timeout})
            return current
        try:
            rows = await connection.execute(
                _LOCK_TRACKS, {"ids": list({current[origin] for origin in pending})}
            )
        except DBAPIError as exc:
            if is_lock_timeout(exc):
                raise TracksBusyError("Las pistas siguen bloqueadas por un merge.") from exc
            if is_deadlock_detected(exc):
                raise TracksBusyError("La base abortó la transacción por un interbloqueo sobre las pistas.") from exc
            raise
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
