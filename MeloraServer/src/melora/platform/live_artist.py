"""Resolver el artista vivo **bloqueándolo** (M24d-2 S10b, hermano de `live_track.py`).

`catalog/artist_identity.resolve_live_artist_id(s)` son lecturas sin bloqueo: sirven para pintar, no para escribir.
Un escritor que lee el artista, deja pasar un merge y luego escribe sobre el absorbido deja algo peor que un dato
raro: deja una fusión que ya no se puede deshacer (p. ej. un MBID colgado del absorbido choca después contra
`ux_artist_provider_ref_one_mbid`).

Aquí se lee con `FOR KEY SHARE`: espera al merge y, en READ COMMITTED, relee la fila ya fusionada. El bloqueo dura
hasta el final de la transacción del llamante, así que debe llamarse **en la misma transacción que la escritura**;
en otra, el bloqueo se suelta antes de escribir y no protege nada.

Vive en `platform/` porque ahí vive ya el de pistas (`live_track.py`) y `platform` no importa ningún dominio, así
que cualquier escritor puede usarlo sin ciclos. (No hay regla de arquitectura que impida al worker importar `catalog`.)

El `lock_timeout` de 2 s es **por nivel de salto, no total**: el bucle emite hasta 21 sentencias, así que con
cadenas largas y un merge en vuelo en cada nivel una petición podría retener su conexión unos 42 s (el motor de
`api` no pone `statement_timeout`). Hoy no es alcanzable (no hay cadenas largas y nada toma un bloqueo conflictivo
sobre `artist`) y la migración 0074 comprimirá las cadenas a un salto. Se documenta; no hay plazo total.

Solo lee y bloquea: nunca redirige (el rol del worker tiene `SELECT (merged_into_id)` pero no `UPDATE`). Depende del
grant `UPDATE (artwork_id)` sobre `artist` (0073): PostgreSQL exige `UPDATE` sobre alguna columna para bloquear filas.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.advisory_lock import is_deadlock_detected, is_lock_timeout
from melora.platform.errors import DatabaseUnavailableError


class ArtistsBusyError(DatabaseUnavailableError):
    """La base no pudo bloquear los artistas: vence el tope de espera (`55P03`) o hay un interbloqueo (`40P01`).

    Solo se traduce, nunca se reintenta: un `40P01` aborta la transacción entera, así que el reintento le toca al
    dueño de la transacción.

    Subtipo y no un `DBAPIError` pelado: un error pelado es invisible para los `except` tipados. El bucle del
    worker de MusicBrainz no lo distingue (captura `Exception` y reintenta); el subtipo es para los escritores de
    la app, cuyas rutas ya responden 503 ante `DatabaseUnavailableError`.
    """


# Saltos permitidos al seguir `merged_into_id`. Hoy (antes de 0074) nada comprime cadenas, así que A en B y B en C
# es un estado posible; 0074 las comprimirá a un salto y entonces el techo solo protegerá de un dato corrupto
# (un ciclo). Es el mismo en singular y en lote (la singular delega en el lote), a diferencia de los resolvedores
# de lectura (docs/improvements.md §53).
_MAX_MERGE_HOPS = 20

# Sin tope, un merge colgado dejaría toda escritura sobre esos artistas esperando con su conexión retenida.
_TIMEOUT_QUERY = text(
    "WITH previous AS (SELECT current_setting('lock_timeout') AS value) "
    "SELECT previous.value AS previous_value, set_config('lock_timeout', '2s', true) FROM previous"
)
# `lock_timeout` local dura toda la transacción, no la sentencia: se repone para que el tope de 2 s no acote lo que
# el llamante haga después. Reponerlo NO suelta los bloqueos ya tomados, que es lo que se quiere.
_RESTORE_TIMEOUT = text("SELECT set_config('lock_timeout', :previous, true)")

# `ORDER BY id`: orden de bloqueo estable entre lotes solapados.
_LOCK_ARTISTS = text(
    "SELECT id, merged_into_id FROM artist WHERE id = ANY(:ids) ORDER BY id FOR KEY SHARE"
)


async def lock_live_artist_ids(
    connection: AsyncConnection, artist_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Pedido -> vivo, con la fila viva bloqueada `FOR KEY SHARE` hasta el fin de la transacción.

    Un id inexistente se devuelve tal cual (la FK del escritor fallaría). Una consulta por nivel de salto.
    Lanza `ArtistsBusyError` si el bloqueo vence o hay un interbloqueo, y `DatabaseUnavailableError` si la cadena
    (o un ciclo) pasa del techo.
    """
    current = {artist_id: artist_id for artist_id in artist_ids}
    pending = set(current)
    if not pending:
        return current
    previous_timeout = (await connection.execute(_TIMEOUT_QUERY)).one().previous_value
    # +1: la última vuelta no salta, solo comprueba que el último artista no está fusionado.
    for _ in range(_MAX_MERGE_HOPS + 1):
        try:
            rows = await connection.execute(
                _LOCK_ARTISTS, {"ids": list({current[origin] for origin in pending})}
            )
        except DBAPIError as exc:
            if is_lock_timeout(exc):
                raise ArtistsBusyError("Los artistas siguen bloqueados por un merge.") from exc
            if is_deadlock_detected(exc):
                raise ArtistsBusyError("La base abortó la transacción por un interbloqueo sobre los artistas.") from exc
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
        if not pending:
            await connection.execute(_RESTORE_TIMEOUT, {"previous": previous_timeout})
            return current
    # Aquí la transacción sigue sana (el error lo lanza Python, no la base), así que el tope de 2 s seguiría puesto
    # para lo que el llamante haga después. Hoy ningún llamador captura este error y sigue con la misma conexión,
    # luego es un peligro latente y no un fallo vivo. No es un `finally`: en `55P03` la transacción ya está abortada
    # y el `set_config` fallaría tapando el error original (además su reversión ya deshace el ajuste local).
    await connection.execute(_RESTORE_TIMEOUT, {"previous": previous_timeout})
    stuck = sorted(str(origin) for origin in pending)
    raise DatabaseUnavailableError(
        f"La cadena de merged_into_id de artistas no termina dentro de {_MAX_MERGE_HOPS} saltos "
        f"desde: {', '.join(stuck)}; posible dato corrupto."
    )


async def lock_live_artist_id(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    """`lock_live_artist_ids` para un solo artista."""
    return (await lock_live_artist_ids(connection, [artist_id]))[artist_id]
