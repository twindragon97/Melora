"""Las escrituras y lecturas de la admisión (migración `0016`).

Mismo patrón que `matching/store.py`: el módulo recibe una `AsyncConnection`
ya abierta y no abre la suya, para que todo lo de aquí pueda vivir dentro de
la **misma** transacción que decide el pipeline de `service.py`. Separar la
decisión (qué hacer) de la escritura (cómo hacerlo) es lo que permite probar
cada SQL por sí solo, como hace `test_matching_store.py`.

La comprobación de la pool **no** vive aquí: la hace
`melora.catalog.availability.load_track_availability`, que ya existe y ya
está probada. Repetirla sería la misma lógica escrita dos veces, y el
`.claude/rules/code-style.md` lo prohíbe sin un motivo real.
"""

from __future__ import annotations

import uuid
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.models import (
    JobPhase,
    JobState,
    OwnJobProgress,
    RequesterOrigin,
    RequesterState,
    is_paused_by_you,
)
from melora.data.advisory_lock import acquire_active_request_quota_lock
from melora.platform.errors import DatabaseUnavailableError

#: Mismo predicado, con los mismos tres valores, que el índice único parcial
#: `ux_acquisition_job_active_per_variant` de la migración `0016`. Tiene que
#: coincidir con el que ve Postgres para que el planificador infiera el mismo
#: índice en el `ON CONFLICT` de `create_job_if_absent`; si algún día cambian
#: los estados terminales, los dos sitios se desincronizan en silencio, así
#: que **no** se reconstruye desde `TERMINAL_STATES` en tiempo de ejecución --
#: habría que tocar la migración (que no se puede alterar retroactivamente)
#: y esta cadena a la vez, a mano, y que lo note quien lo cambie.
TERMINAL_STATES_SQL = "'available', 'failed', 'cancelled'"


# El registro central (regla 4) propone 5 s como techo de arranque para todo
# advisory lock del proyecto. `AcquisitionSettings` no tiene todavía un
# ajuste propio para esto -- M13 no lo pedía --, así que se usa aquí el valor
# ya documentado en vez de abrir una ruta de configuración nueva fuera del
# alcance de este arreglo.
_ACTIVE_REQUEST_QUOTA_LOCK_TIMEOUT_MS = 5000


def _active_request_quota_lock_objid(user_id: uuid.UUID) -> int:
    """Deriva el `objid` (entero de 32 bits con signo) a partir de un `user_id`.

    `pg_advisory_xact_lock(classid, objid)` toma dos `int4`, y un UUID (128
    bits) no cabe en uno. El CRC32 de los 16 bytes del UUID da un entero
    determinista y estable entre procesos -- no depende de `PYTHONHASHSEED`
    ni de la representación en memoria del objeto, al contrario que
    `hash()` -- en el rango `[0, 2**32 - 1]`; se reinterpreta como entero
    con signo restando `2**32` a la mitad superior, que es el rango que
    Postgres espera para un `int4`.

    Una colisión entre dos `user_id` distintos es posible (CRC32 no es
    criptográfico) pero no es un problema de corrección: como mucho
    serializa entre sí a dos usuarios sin relación -- un coste de
    rendimiento, nunca de integridad, porque cada petición sigue contando y
    comparando *su propia* cuota correctamente dentro de la sección crítica.

    Se queda en este módulo y no en `data/advisory_lock.py` (a diferencia del
    envoltorio de la clave, que sí se movió allí): esta derivación conoce
    `user_id` y la forma concreta en que la admisión deriva un `objid` para
    *su* clave, mientras que `advisory_lock.py` es mecánica genérica
    compartida por claves que no tienen nada que ver entre sí (migraciones,
    bootstrap del Owner, cuota). Mover la derivación allí acoplaría ese
    módulo genérico a un detalle de un solo llamador sin ganar nada: cada
    clave futura que necesite derivar su propio `objid` a partir de otra cosa
    (no necesariamente un `user_id`) seguiría necesitando su propia función,
    así que centralizarla no evita duplicación real, solo la desplaza.
    """
    unsigned = zlib.crc32(user_id.bytes)
    return unsigned - 2**32 if unsigned >= 2**31 else unsigned


async def lock_active_request_quota(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> None:
    """Advisory lock por usuario (clave 5), antes de tocar la cuota.

    ADR-0005 §5.7: bajo `READ COMMITTED`, contar-comparar-insertar sin este
    lock es una carrera real -- dos peticiones simultáneas del mismo usuario
    pueden contar las dos por debajo del límite antes de que cualquiera
    escriba, y las dos pasan, superando el límite entre ambas. Quien llama
    debe tomarlo como la primera sentencia de la transacción de admisión
    (antes de `track_variant_key`, de la pool y de la cuota): así la
    serialización cubre toda la decisión, no solo el recuento.

    Delega en `data.advisory_lock.acquire_active_request_quota_lock`, el
    envoltorio público con nombre de la clave 5 -- mismo patrón que
    `acquire_migrations_lock`/`acquire_owner_bootstrap_lock` para las claves 1
    y 2. Antes esta función llamaba directamente a la mecánica privada
    (`_acquire_advisory_xact_lock`) importada desde aquí, una excepción al
    patrón del módulo que quedó anotada para corregirse; ya no hay ninguna
    excepción: `acquisition/store.py` solo deriva el `objid` (que es su
    responsabilidad, ver `_active_request_quota_lock_objid`) y pide el lock
    a través del envoltorio, igual que cualquier otra clave.
    """
    await acquire_active_request_quota_lock(
        connection,
        objid=_active_request_quota_lock_objid(user_id),
        lock_timeout_ms=_ACTIVE_REQUEST_QUOTA_LOCK_TIMEOUT_MS,
    )


@dataclass(frozen=True, slots=True)
class LiveJob:
    """Un job no terminal para un `(track_id, variant_key)`, tal y como lo ve
    la admisión. Como mucho hay uno, por el índice único parcial.
    """

    id: uuid.UUID
    state: JobState


@dataclass(frozen=True, slots=True)
class PreviousFailure:
    """El job `failed` más reciente con el que este usuario tuvo relación.

    No incluye los que el propio usuario canceló (`job_requester.state =
    'cancelled'`): cancelar es decir "ya no me interesa", y la política del
    §8 ("Try again") es sobre lo que sigue abierto para él, no sobre lo que
    él mismo cerró.
    """

    job_id: uuid.UUID


async def track_variant_key(
    connection: AsyncConnection, track_id: uuid.UUID
) -> str | None:
    """El `variant_key` propio de esta pista, o `None` si la pista no existe.

    Existe para que el pipeline pueda rechazar una llamada cuyo `variant_key`
    no es el de la pista (ADR-0001 §3: cada `Track` **es** una variante) antes
    de escribir nada. La migración `0016` no impone esta coincidencia con una
    clave ajena -- ver su docstring --, así que sin esta comprobación un
    `variant_key` ajeno crearía un job que no corresponde a ninguna variante
    real de la pista.
    """
    return await connection.scalar(
        text("SELECT variant_key FROM track WHERE id = :track_id"),
        {"track_id": track_id},
    )


#: Techo de saltos al seguir `merged_into_id` (ADR-0001 §9). Una fusión real
#: apunta "hacia adelante" (de la pista retirada a la superviviente), así que
#: una cadena genuina es corta -- en la práctica 1 salto, rarísimo más de 2.
#: El techo existe solo para que un dato corrupto (un ciclo, o una cadena
#: deliberadamente larga) no convierta esta función en un bucle infinito
#: *dentro* de la transacción de admisión, con el advisory lock del usuario
#: ya tomado -- eso colgaría cualquier otra petición suya, no solo esta.
_MAX_MERGE_CHAIN_DEPTH = 20

_SELECT_MERGED_INTO_SQL = text("SELECT merged_into_id FROM track WHERE id = :track_id")


async def resolve_live_track_id(
    connection: AsyncConnection, track_id: uuid.UUID
) -> uuid.UUID:
    """E1 (ADR-0005 §3): la identidad **vigente**, siguiendo `merged_into_id`.

    ADR-0001 §9 describe la vigencia como "sigue `merged_into_id`, y también
    `TrackAlias` si existe". `TrackAlias` **no** está implementada todavía
    (no es una tabla del esquema actual), así que en M13 "vigente" se reduce
    a esta cadena -- no hay nada más que seguir.

    El caso normal (sin fusión) no toca la base más que una vez y devuelve
    `track_id` tal cual. Si la pista fue fusionada -- una, o varias veces
    encadenadas (A fusionada en B, fusionada en C) -- sigue la cadena hasta
    la fila cuyo `merged_into_id` es `NULL`.

    No comprueba que `track_id` exista: quien llama (`service.py`) ya lo hizo
    antes de invocar esta función, al pedir su `variant_key` propio.
    """
    current = track_id
    seen = {current}
    for _ in range(_MAX_MERGE_CHAIN_DEPTH):
        merged_into = await connection.scalar(
            _SELECT_MERGED_INTO_SQL, {"track_id": current}
        )
        if merged_into is None:
            return current
        if merged_into in seen:
            # No debería ser alcanzable por el flujo normal de fusión (que
            # solo apunta hacia una pista que sobrevive, nunca hacia atrás),
            # así que esto es un dato corrupto. Fallar explícito es más
            # honesto que devolver cualquier id de la cadena: mismo criterio
            # que el resto del módulo usa para "no debería poder pasar"
            # (ver `service.py`, rama `concurrent_job is None`).
            raise DatabaseUnavailableError(
                f"Ciclo en merged_into_id siguiendo la pista {track_id}: "
                f"{merged_into} ya estaba en la cadena."
            )
        seen.add(merged_into)
        current = merged_into
    raise DatabaseUnavailableError(
        f"La cadena de merged_into_id desde {track_id} no termina dentro de "
        f"{_MAX_MERGE_CHAIN_DEPTH} saltos; posible dato corrupto."
    )


_SELECT_MERGED_INTO_MANY_SQL = text(
    "SELECT id, merged_into_id FROM track WHERE id = ANY(:ids)"
)


async def resolve_live_track_ids(
    connection: AsyncConnection, track_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """`resolve_live_track_id` para un lote: pedido -> vigente, con consultas independientes de su tamaño.

    Existe la singular, pero `GET /me/library/tracks/contains` acepta hasta 50
    ids y la llama el cliente en cada pantalla: resolverlos uno a uno sería un
    N+1 (hasta 51 consultas) para un caso, el normal, en que ninguno está
    fusionado. Aquí se hace una consulta por **nivel de salto**, no por id: una
    sin fusiones, dos con ellas (0071 comprime las cadenas a un salto).

    Misma semántica que la singular: un id sin fusionar -- o inexistente -- se
    devuelve tal cual, y un ciclo o una cadena de más de
    `_MAX_MERGE_CHAIN_DEPTH` saltos lanza `DatabaseUnavailableError`.
    """
    current = {track_id: track_id for track_id in track_ids}
    seen = {track_id: {track_id} for track_id in track_ids}
    pending = set(current)
    for _ in range(_MAX_MERGE_CHAIN_DEPTH):
        if not pending:
            return current
        result = await connection.execute(
            _SELECT_MERGED_INTO_MANY_SQL, {"ids": list({current[origin] for origin in pending})}
        )
        merged_into = {row.id: row.merged_into_id for row in result}
        still_pending: set[uuid.UUID] = set()
        for origin in pending:
            next_id = merged_into.get(current[origin])
            if next_id is None:
                continue
            if next_id in seen[origin]:
                raise DatabaseUnavailableError(
                    f"Ciclo en merged_into_id siguiendo la pista {origin}: "
                    f"{next_id} ya estaba en la cadena."
                )
            seen[origin].add(next_id)
            current[origin] = next_id
            still_pending.add(origin)
        pending = still_pending
    raise DatabaseUnavailableError(
        f"Hay cadenas de merged_into_id que no terminan dentro de "
        f"{_MAX_MERGE_CHAIN_DEPTH} saltos; posible dato corrupto."
    )


_FIND_LIVE_JOB_SQL = text(
    "SELECT id, state FROM acquisition_job "
    "WHERE track_id = :track_id AND variant_key = :variant_key "
    f"AND state NOT IN ({TERMINAL_STATES_SQL}) "
    "FOR UPDATE"
)


async def find_live_job(
    connection: AsyncConnection, *, track_id: uuid.UUID, variant_key: str
) -> LiveJob | None:
    """El job no terminal de esta variante, si lo hay.

    A lo sumo una fila: lo impone el índice único parcial de `0016`, no esta
    consulta.

    `FOR UPDATE` (H3, ADR-0005 §7.4: *"la inserción de un solicitante toma el
    bloqueo de la fila del job. No hay estado intermedio observable donde una
    petición se pierda"*). Sin el bloqueo, esta lectura y una cancelación
    concurrente del último solicitante (que también tendría que tomar este
    mismo bloqueo antes de decidir si el job se queda sin nadie) pueden
    entrelazarse así: A lee el job como vivo y decide adjuntarse: *mientras*,
    la cancelación de B lo pasa a terminal y confirma; luego A confirma su
    `attach_requester` sobre un job que ya está muerto -- la petición de A se
    pierde en silencio, sin error y sin job, que es exactamente el agujero
    que el ADR prohíbe.

    Con `FOR UPDATE`, si la fila está bloqueada por la transacción de
    cancelación, esta consulta espera a que esa transacción confirme (o
    deshaga) y relee la fila ya actualizada -- es el comportamiento
    documentado de Postgres para `FOR UPDATE` contra una fila en vuelo, no una
    propiedad que haya que forzar a mano. Si el job ya pasó a terminal, el
    `WHERE state NOT IN (...)` de arriba ya no lo selecciona: `find_live_job`
    devuelve `None` y quien llama cae por la rama de "no hay job vivo" (crea
    uno nuevo o se adjunta al que de verdad está vivo), nunca por la rama que
    adjuntaría a un job muerto.
    """
    row = (
        await connection.execute(
            _FIND_LIVE_JOB_SQL, {"track_id": track_id, "variant_key": variant_key}
        )
    ).one_or_none()
    return None if row is None else LiveJob(id=row.id, state=JobState(row.state))


_FIND_LIVE_REQUESTER_SQL = text(
    "SELECT state FROM job_requester "
    "WHERE job_id = :job_id AND user_id = :user_id AND state IN ('active', 'paused')"
)


async def find_live_requester_state(
    connection: AsyncConnection, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> RequesterState | None:
    """El estado (`active`/`paused`) de la relación viva de este usuario con
    este job, o `None` si no tiene ninguna.

    H5: antes esto se exponía como `has_live_requester` (un `bool`), y
    `service.py` lo usaba para un atajo único -- "ya es solicitante vivo,
    repetir la petición no escribe nada". Eso funde dos casos que no son lo
    mismo: un usuario `active` que repite la petición es, en efecto, la
    misma petición otra vez (idempotencia, ADR-0005 §3); un usuario `paused`
    que la repite está **reanudando** ("Pause my downloads" es de D-57, y la
    reanudación es pedir otra vez). Devolver solo `bool` trataba a los dos
    igual y dejaba la rama `DO UPDATE SET state = 'active'` de
    `attach_requester` -- escrita justo para la reanudación -- sin ningún
    camino del pipeline que la alcanzara. Quien llama decide qué hacer con
    cada estado; esta función solo informa cuál es.
    """
    row = (
        await connection.execute(
            _FIND_LIVE_REQUESTER_SQL, {"job_id": job_id, "user_id": user_id}
        )
    ).one_or_none()
    return None if row is None else RequesterState(row.state)


_COUNT_ACTIVE_REQUESTS_SQL = text(
    "SELECT count(*) FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "WHERE jr.user_id = :user_id AND jr.state = 'active' "
    f"AND j.state NOT IN ({TERMINAL_STATES_SQL})"
)


async def count_active_requests(connection: AsyncConnection, *, user_id: uuid.UUID) -> int:
    """Cuántas solicitudes **activas** tiene ya este usuario (ADR-0005 §5.7).

    Ni diferidas (M14, no existen todavía) ni históricas (`cancelled`, o un
    job ya terminal) cuentan: la tabla de §5.7 las excluye explícitamente.
    """
    return (
        await connection.execute(_COUNT_ACTIVE_REQUESTS_SQL, {"user_id": user_id})
    ).scalar_one()


_FIND_PREVIOUS_FAILURE_SQL = text(
    "SELECT j.id AS job_id FROM acquisition_job j "
    "JOIN job_requester jr ON jr.job_id = j.id "
    "WHERE j.track_id = :track_id AND j.variant_key = :variant_key "
    "  AND j.state = 'failed' AND jr.user_id = :user_id AND jr.state <> 'cancelled' "
    "ORDER BY j.terminal_at DESC NULLS LAST, j.created_at DESC "
    "LIMIT 1"
)


async def find_previous_failure(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    variant_key: str,
    user_id: uuid.UUID,
) -> PreviousFailure | None:
    """El `failed` más reciente de este usuario para esta variante, si hay uno.

    `service.py` la consulta siempre, haya o no un job vivo para esta
    variante (ADR-0005 §3, paso 4 antes que el paso 5 de convergencia): un
    job vivo puede ser de otro usuario, y la política `on_failed` de este
    usuario sobre su propio `failed` previo no depende de lo que otro esté
    haciendo ahora mismo. Lo único que se salta esta consulta es el atajo de
    idempotencia (este mismo usuario ya es solicitante vivo del job vivo),
    que se resuelve antes y sin tocar `on_failed` en absoluto.
    """
    job_id = await connection.scalar(
        _FIND_PREVIOUS_FAILURE_SQL,
        {"track_id": track_id, "variant_key": variant_key, "user_id": user_id},
    )
    return None if job_id is None else PreviousFailure(job_id=job_id)


#: Convergencia (ADR-0005 §3, paso 5): `INSERT ... ON CONFLICT` contra el
#: único parcial `ux_acquisition_job_active_per_variant`. El `WHERE` de aquí
#: tiene que coincidir con el predicado del índice para que Postgres lo
#: infiera -- es un índice **parcial**, así que sin el predicado explícito en
#: el `ON CONFLICT` Postgres no sabe a qué índice se refiere y rechaza la
#: sentencia con "no unique or exclusion constraint matching the ON CONFLICT
#: specification".
#:
#: El estado inicial es `queued`, no `requested` (m13-download.md §2.2).
#: ADR-0005 §2 define `requested -> resolving -> queued`, con `resolving`
#: como el hueco donde un worker elegiría la fuente. Pero en M13 no hay
#: elección de fuente (§2.1: una sola fuente, un stream siempre domina por
#: D-70), así que `resolving` no tiene nada que hacer -- y antes de este
#: cambio nada escribía `queued` para un job recién creado, con lo que
#: ninguna descarga arrancaba nunca (medido). Saltar a un estado vacío no es
#: fidelidad al ADR, es una cola que no avanza. Se escribe aquí, en el propio
#: `INSERT` de la convergencia, y no con un `UPDATE` aparte al final de la
#: transacción de admisión: la identidad (E1) ya quedó resuelta antes de
#: llegar a este `INSERT`, así que no hay ningún trabajo pendiente que
#: justifique que la fila pase, ni que sea observable, por `requested` dentro
#: de esta misma transacción -- un segundo `UPDATE` sería una escritura extra
#: sin ningún lector entre medias.
#:
#: Cuando exista la elección de fuente, este `INSERT` volverá a dejar
#: `requested` y un worker hará la transición a `resolving` y luego a
#: `queued` -- ese día esto se lee como recuperar el salto que M13 se salta
#: a propósito, no como inventar uno nuevo.
_CREATE_JOB_SQL = text(
    "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
    "VALUES (:id, :track_id, :variant_key, 'queued') "
    "ON CONFLICT (track_id, variant_key) "
    f"WHERE state NOT IN ({TERMINAL_STATES_SQL}) "
    "DO NOTHING "
    "RETURNING id"
)


async def create_job_if_absent(
    connection: AsyncConnection, *, track_id: uuid.UUID, variant_key: str
) -> uuid.UUID | None:
    """Crea el job en `queued` (M13: sin pick de fuente, ver el comentario de
    `_CREATE_JOB_SQL`), o `None` si otra transacción ganó la carrera.

    `None` no es un error: significa que entre la lectura de `find_live_job`
    y este `INSERT` otra petición concurrente creó el job primero -- es
    exactamente la convergencia bajo contención real que ADR-0005 §15 (I1)
    exige, y quien llama debe volver a `find_live_job` para adjuntarse al que
    ganó, no reintentar la creación.
    """
    new_id = uuid.uuid4()
    row = (
        await connection.execute(
            _CREATE_JOB_SQL,
            {"id": new_id, "track_id": track_id, "variant_key": variant_key},
        )
    ).one_or_none()
    return None if row is None else row.id


# --- Reencolado de un job a `queued` (M2, revisión posterior a M13) --------
#
# Dos rutas devuelven un job a `queued`: el reintento automático tras un fallo
# clasificado como reintentable, y el reaper tras un lease vencido todavía
# por debajo de `max_lease_recoveries`. El "Try again" manual ya no reencola:
# crea un job nuevo (ADR-0005, enmienda 2026-11-11) y cierra antes las
# solicitudes propias del `failed` con `close_own_failed_requests`; el
# reintento masivo de admin tampoco reencola: mueve los solicitantes con
# `move_requesters_to_job`. Ningún camino reencola un `failed`. Las dos
# rutas que quedan limpian el progreso (`bytes_done`, `bytes_total`,
# `progress_updated_at`) del intento muerto -- D-37 prohíbe un dato que miente
# sin parecer roto, aquí un porcentaje de una descarga que ya no corre.
#
# `worker.py` conserva el resto de su SQL (reclamación, lease, progreso,
# `job_attempt`) por la decisión ya documentada en su docstring de módulo:
# sólo se mueven aquí las sentencias de reencolado, que son las que
# divergieron.

# §5.2.1 punto 1: un "Try again" abre un job nuevo, así que las solicitudes
# del usuario sobre el `failed` viejo se cierran de una vez; si no, ese job
# seguiría listado como fallo suyo junto al nuevo. Solo las filas de este
# usuario: las de otros siguen ligadas a su propio fallo.
_CLOSE_OWN_FAILED_REQUESTS_SQL = text(
    "UPDATE job_requester AS jr SET state = 'cancelled', resolved_at = now() "
    "FROM acquisition_job AS j "
    "WHERE j.id = jr.job_id AND j.state = 'failed' "
    "  AND j.track_id = :track_id AND j.variant_key = :variant_key "
    "  AND jr.user_id = :user_id AND jr.state IN ('active', 'paused')"
)


async def close_own_failed_requests(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    track_id: uuid.UUID,
    variant_key: str,
) -> int:
    """Cierra todas las solicitudes de este usuario sobre jobs `failed` de la variante.

    Devuelve cuántas filas cerró.
    """
    result = await connection.execute(
        _CLOSE_OWN_FAILED_REQUESTS_SQL,
        {"user_id": user_id, "track_id": track_id, "variant_key": variant_key},
    )
    return result.rowcount


# §6.3.1 Decisión 1: el reintento masivo de admin mueve los solicitantes de un
# `failed` F a su job destino T conservando su estado (`active`/`paused`).
# `attach_requester` no sirve: fija `active` y su `DO UPDATE` pisaría la pausa.
# Estados de `job_requester`: active, paused, cancelled, fulfilled. Sólo
# `active`/`paused` se mueven: `fulfilled` es un cierre por éxito y un job
# `failed` no puede tenerlo, así que se deja intacto (y el índice parcial
# `ux_job_requester_live` tampoco lo cubre). `cancelled` no se mueve.
_COPY_REQUESTERS_SQL = text(
    "INSERT INTO job_requester "
    "(id, job_id, user_id, origin, state, requested_at, loose_requested_at) "
    "SELECT gen_random_uuid(), :to_job_id, user_id, origin, state, "
    "       requested_at, loose_requested_at "
    "FROM job_requester WHERE job_id = :from_job_id AND state IN ('active', 'paused') "
    "ON CONFLICT (job_id, user_id) WHERE state IN ('active', 'paused') DO NOTHING"
)
_CLOSE_MOVED_REQUESTERS_SQL = text(
    "UPDATE job_requester SET state = 'cancelled', resolved_at = now() "
    "WHERE job_id = :from_job_id AND state IN ('active', 'paused') "
    "RETURNING user_id"
)


@dataclass(frozen=True, slots=True)
class MovedRequesters:
    """Resultado de `move_requesters_to_job`.

    `row_count` son las filas no canceladas que tenía F (la auditoría cuenta
    filas); `user_ids` los usuarios distintos, para reapuntar lotes y
    recalcular rango por usuario.
    """

    row_count: int
    user_ids: tuple[uuid.UUID, ...]


async def move_requesters_to_job(
    connection: AsyncConnection,
    *,
    from_job_id: uuid.UUID,
    to_job_id: uuid.UUID,
) -> MovedRequesters:
    """Copia las solicitudes vivas de F a T, cierra las de F y libera `cancel_requested` de T.

    Si el usuario ya tiene fila viva en T se respeta la suya (`DO NOTHING`).
    El rango `eff_*` de las filas nuevas lo recalcula el servicio con
    `recompute_effective_rank` por usuario.
    """
    await connection.execute(
        _COPY_REQUESTERS_SQL, {"from_job_id": from_job_id, "to_job_id": to_job_id}
    )
    closed = (
        await connection.execute(_CLOSE_MOVED_REQUESTERS_SQL, {"from_job_id": from_job_id})
    ).all()
    await connection.execute(_CLEAR_CANCEL_REQUESTED_SQL, {"job_id": to_job_id})
    return MovedRequesters(
        row_count=len(closed),
        user_ids=tuple(dict.fromkeys(row.user_id for row in closed)),
    )


#: H-4 (auditoría de seguridad M13): fencing. A diferencia de
#: `requeue_job_after_lease_expiry` (abajo), que es la sentencia del
#: *reaper* y no lleva `locked_by` -- el reaper es justamente quien le quita
#: el job a un worker zombi, así que exigirle su propio `locked_by` no tendría
#: sentido --, esta sentencia la ejecuta el *propio worker* que cree seguir
#: siendo dueño del intento tras un fallo clasificado como reintentable. Sin
#: `locked_by = :worker_id AND state = 'downloading'`, un worker con el lease
#: ya vencido (H-5 es justo lo que hace probable ese escenario) reencolaría
#: un job que el reaper ya reencoló o que otro worker ya reclamó, pisando su
#: intento. `rowcount == 0` es la señal de que eso pasó: quien llama
#: (`worker.py::_finish_failure`) debe tratarlo como "me quitaron el job" y no
#: escribir nada más.
_RETRY_AFTER_TRANSIENT_FAILURE_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'queued', phase = NULL, attempts = :attempts, "
    "  next_attempt_at = now() + make_interval(secs => CAST(:backoff_seconds AS double precision)), "
    "  failure_class = :failure_class, failure_reason = :failure_reason, "
    "  bytes_done = 0, bytes_total = NULL, progress_updated_at = NULL "
    "WHERE id = :job_id AND locked_by = :worker_id AND state = 'downloading' "
    "  AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = acquisition_job.id "
    "    AND attempt_no = :attempt_no AND ended_at IS NULL)"
)


async def retry_job_after_transient_failure(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    attempt_no: int,
    attempts: int,
    backoff_seconds: float,
    failure_class: str,
    failure_reason: str,
) -> bool:
    """Reencola tras un fallo que `decide_failure_disposition` (`worker.py`)
    clasificó como reintentable y con cupo (`RetryDisposition`, ADR-0005 §8).

    A diferencia del reencolado de un `failed` (que ya no existe: ahora se
    crea un job nuevo), `attempts` **no** se pone a 0: ya
    trae el valor incrementado que decidió la disposición -- es el mismo
    contador de presupuesto, que aquí avanza en vez de reiniciarse.

    Devuelve si el `UPDATE` fenced tocó la fila (`True`) o si el job ya no
    era de `worker_id` (`False`, H-4) -- quien llama decide qué hacer con
    cada caso, esta función solo informa cuál fue.
    """
    result = await connection.execute(
        _RETRY_AFTER_TRANSIENT_FAILURE_SQL,
        {
            "job_id": job_id,
            "worker_id": worker_id,
            "attempt_no": attempt_no,
            "attempts": attempts,
            "backoff_seconds": backoff_seconds,
            "failure_class": failure_class,
            "failure_reason": failure_reason,
        },
    )
    return result.rowcount > 0


_REQUEUE_AFTER_LEASE_EXPIRY_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'queued', phase = NULL, attempts = :attempts, "
    "  lease_recoveries = :lease_recoveries, "
    "  next_attempt_at = now() + make_interval(secs => CAST(:backoff_seconds AS double precision)), "
    "  failure_class = :failure_class, failure_reason = :failure_reason, "
    "  bytes_done = 0, bytes_total = NULL, progress_updated_at = NULL "
    "WHERE id = :job_id"
)


async def requeue_job_after_lease_expiry(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    attempts: int,
    lease_recoveries: int,
    backoff_seconds: float,
    failure_class: str,
    failure_reason: str,
) -> None:
    """Reencola tras un lease vencido que el reaper recupera (ADR-0005 §9),
    todavía por debajo de `max_lease_recoveries` (`LeaseRequeueDisposition`).

    Ver `retry_job_after_transient_failure` sobre por qué las tres rutas de
    reencolado tienen que limpiar el mismo progreso.
    """
    await connection.execute(
        _REQUEUE_AFTER_LEASE_EXPIRY_SQL,
        {
            "job_id": job_id,
            "attempts": attempts,
            "lease_recoveries": lease_recoveries,
            "backoff_seconds": backoff_seconds,
            "failure_class": failure_class,
            "failure_reason": failure_reason,
        },
    )


#: Adjuntar o reactivar un solicitante (ADR-0005 §3, paso 5/6). El predicado
#: del `ON CONFLICT` tiene que coincidir con `ux_job_requester_live` (`0016`),
#: por el mismo motivo que `_CREATE_JOB_SQL`.
#:
#: `DO UPDATE` y no `DO NOTHING`: cuando la fila en conflicto está `paused`,
#: reactivarla a `active` es el efecto que se busca (un usuario que reanuda
#: pidiendo otra vez). Cuando ya está `active`, la actualización no cambia
#: nada observable, pero sigue sin añadir una fila -- que es lo único que la
#: idempotencia exige.
#:
#: `loose_requested_at` (D-228, ADR-0028 §5.2): una petición suelta la fija; una
#: de lote nunca la quita. Si la fila ya existía por un lote, la suelta también
#: la adelanta. Se conserva la primera marca: pedir dos veces lo mismo no
#: retrasa la pista detrás de lo que se pidió en medio.
_ATTACH_REQUESTER_SQL = text(
    "INSERT INTO job_requester (id, job_id, user_id, origin, state, loose_requested_at) "
    "VALUES (:id, :job_id, :user_id, :origin, 'active', "
    "        CASE WHEN :is_loose THEN now() ELSE NULL END) "
    "ON CONFLICT (job_id, user_id) WHERE state IN ('active', 'paused') "
    "DO UPDATE SET state = 'active', resolved_at = NULL, "
    "  loose_requested_at = CASE WHEN :is_loose "
    "    THEN COALESCE(job_requester.loose_requested_at, now()) "
    "    ELSE job_requester.loose_requested_at END "
    "RETURNING id"
)

#: Orígenes que ADR-0028 §5.2 llama «suelta» (D-228). Es la excepción
#: declarada a «el origen no es una rama de comportamiento» (ADR-0003 frontera
#: 12): el ADR de M15 define el rango por origen, y la migración 0035 rellenó
#: `loose_requested_at` con el mismo criterio.
LOOSE_ORIGINS = frozenset({RequesterOrigin.PLAY_CONFIRM, RequesterOrigin.EXPLICIT_DOWNLOAD})

#: Derivación única de `eff_*` (ADR-0028 §5.2; ADR-0005 §16.6). Espejo en
#: tiempo de ejecución de `_BACKFILL_EFF` de la migración 0035, con una
#: diferencia: aquella sólo escribía cabezas, ésta también **repone** el valor
#: por defecto `(-1, NULL, NULL)` cuando ya no hay lote que gobierne o la
#: solicitud es suelta. `R(u,j)` = items del usuario en lotes activos, en
#: `deferred`/`active`/`needs_pick`, que apuntan al job; manda el de menor
#: `position`, y a igualdad el lote más reciente y luego el de menor id.
#: Siempre se filtra por el `user_id` del lote.
_RECOMPUTE_EFFECTIVE_RANK_SQL = text(
    """
    UPDATE job_requester AS requester
    SET eff_local_rank = derived.local_rank,
        eff_bulk_created_at = derived.bulk_created_at,
        eff_bulk_id = derived.bulk_id
    FROM (
        SELECT candidate.id,
               COALESCE(head.position, -1) AS local_rank,
               head.created_at AS bulk_created_at,
               head.bulk_id AS bulk_id
        FROM job_requester AS candidate
        LEFT JOIN LATERAL (
            SELECT item.position, bulk.created_at, bulk.id AS bulk_id
            FROM bulk_download_request AS bulk
            JOIN bulk_download_item AS item ON item.bulk_id = bulk.id
            WHERE bulk.user_id = candidate.user_id
              AND bulk.state = 'active'
              AND item.job_id = candidate.job_id
              AND item.state IN ('deferred', 'active', 'needs_pick')
              AND candidate.loose_requested_at IS NULL
            ORDER BY item.position ASC, bulk.created_at DESC, bulk.id ASC
            LIMIT 1
        ) AS head ON true
        WHERE candidate.user_id = :user_id
          AND candidate.job_id = ANY(:job_ids)
          AND candidate.state IN ('active', 'paused')
    ) AS derived
    WHERE requester.id = derived.id
      AND (requester.eff_local_rank, requester.eff_bulk_created_at, requester.eff_bulk_id)
          IS DISTINCT FROM (derived.local_rank, derived.bulk_created_at, derived.bulk_id)
    """
)


async def recompute_effective_rank(
    connection: AsyncConnection, *, user_id: uuid.UUID, job_ids: Sequence[uuid.UUID]
) -> None:
    """Pone al día `eff_*` de las solicitudes vivas de `user_id` sobre `job_ids`.

    Único sitio que calcula `eff_*`: lo llaman todos los caminos que cambian
    qué lotes activos del usuario tienen esa pista (alta de solicitud, alta de
    lote, admisión del drenador, cancelación de lote). **Precondición:** la
    clave 5 de `user_id` está tomada en `connection`. Sólo escribe las filas
    cuyo valor cambia.
    """
    if not job_ids:
        return
    await connection.execute(
        _RECOMPUTE_EFFECTIVE_RANK_SQL,
        {"user_id": user_id, "job_ids": list(set(job_ids))},
    )

#: H3 (ADR-0005 §7.4): si el job estaba `downloading` con `cancel_requested
#: = true` -- el último solicitante pidió cancelar y el worker todavía no
#: llegó a su punto de control -- y *antes* de eso llega alguien que sí lo
#: quiere, la bandera deja de significar lo que significaba cuando se puso:
#: ya no es verdad que "nadie lo quiere". Dejarla en `true` haría que el
#: worker abortara cooperativamente un intento que tiene, ahora, un
#: solicitante vivo -- la misma clase de petición perdida en silencio que el
#: `FOR UPDATE` de `find_live_job` existe para evitar, solo que aquí ocurre
#: *después* de adjuntarse en vez de impedir el adjuntarse. Se limpia en la
#: misma transacción que el `INSERT`/`DO UPDATE` de arriba, bajo el mismo
#: bloqueo de fila que ya tomó `find_live_job` -- no hace falta un `FOR
#: UPDATE` propio aquí.
_CLEAR_CANCEL_REQUESTED_SQL = text(
    "UPDATE acquisition_job SET cancel_requested = false "
    "WHERE id = :job_id AND cancel_requested"
)


async def attach_requester(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    origin: RequesterOrigin,
) -> uuid.UUID:
    """Adjunta a este usuario como solicitante del job, o reactiva el que ya tenía.

    Si el usuario tenía una fila `cancelled` para este mismo job -- un
    interés anterior que ya se cerró --, el `ON CONFLICT` no la cubre (está
    fuera del índice parcial) y esto inserta una fila **nueva**: es un
    interés distinto, no la reactivación del viejo (ADR-0005 §7,
    "cancelar/volver a pedir").

    También limpia `cancel_requested` si estaba puesto (H3): adjuntar a un
    solicitante nuevo es la prueba de que, ahora, alguien sí quiere este job,
    así que una cancelación pedida por quien ya no está no puede seguir en
    pie. Es una decisión de este arreglo, no una cita literal del ADR -- el
    §7.4 solo exige que la petición nueva no se pierda, no dice qué hacer con
    una cancelación cooperativa ya en vuelo -- y se señala aquí para que se
    revise: la alternativa (dejar que el worker aborte y que el solicitante
    nuevo reciba un job que pasa a `cancelled` bajo él) contradice la lectura
    más simple de "no hay estado intermedio observable donde una petición se
    pierda".
    """
    row = (
        await connection.execute(
            _ATTACH_REQUESTER_SQL,
            {
                "id": uuid.uuid4(),
                "job_id": job_id,
                "user_id": user_id,
                "origin": origin.value,
                "is_loose": origin in LOOSE_ORIGINS,
            },
        )
    ).one()
    await connection.execute(_CLEAR_CANCEL_REQUESTED_SQL, {"job_id": job_id})
    await recompute_effective_rank(connection, user_id=user_id, job_ids=[job_id])
    return row.id


# --- Retirada de la solicitud propia (D-35, ADR-0005 §7) ---------------------


@dataclass(frozen=True, slots=True)
class LockedJob:
    """Un job tal y como lo ve `withdraw_request`, con su fila ya bloqueada.

    A diferencia de `LiveJob`, esto se obtiene por `id` y admite **cualquier**
    estado, incluidos los tres terminales: §7.3 necesita distinguir
    `validating` de los terminales (no hace nada en ninguno de los dos, pero
    por motivos distintos -- ver `withdraw_request`), así que filtrar aquí los
    terminales como hace `find_live_job` escondería esa distinción detrás de
    un `None` que no dice cuál de los dos casos fue.
    """

    id: uuid.UUID
    state: JobState


_LOCK_JOB_SQL = text("SELECT id, state FROM acquisition_job WHERE id = :job_id FOR UPDATE")


async def lock_job(connection: AsyncConnection, *, job_id: uuid.UUID) -> LockedJob | None:
    """Bloquea la fila del job (si existe) para toda la operación de retirada.

    `None` si el job no existe -- caso legítimo bajo D-83 (enmascaramiento):
    quien llama no puede, a partir de esto, distinguir "no existe" de "existe
    y no es mío", así que `withdraw_request` tiene que tratar ambos igual.

    El `FOR UPDATE` es el mismo recurso que `find_live_job` ya usa y por el
    mismo motivo (ADR-0005 §7.4): sin bloquear la fila, dos retiradas
    concurrentes del mismo job (el único solicitante y, a la vez, alguien que
    está pidiendo de nuevo) podrían entrelazarse de forma que las dos vean
    "todavía queda alguien" o las dos vean "ya no queda nadie", según el orden
    exacto en que lean -- la misma clase de carrera, solo que aquí decide si
    el job se cancela de más o se queda vivo de más.
    """
    row = (
        await connection.execute(_LOCK_JOB_SQL, {"job_id": job_id})
    ).one_or_none()
    return None if row is None else LockedJob(id=row.id, state=JobState(row.state))


_MARK_REQUESTER_CANCELLED_SQL = text(
    "UPDATE job_requester AS jr SET state = 'cancelled', resolved_at = now() "
    "FROM acquisition_job AS j "
    "WHERE jr.job_id = :job_id AND jr.user_id = :user_id "
    "  AND jr.state IN ('active', 'paused') "
    "  AND j.id = jr.job_id "
    # M14 §3.3: cancelar un lote solo retira las solicitudes que el propio lote
    # hizo (`origin = download_all`). `NULL` = sin filtro (la retirada suelta).
    # Una solicitud que el usuario también pidió suelta (D-228) no es sólo del
    # lote: cancelar el lote no la retira, aunque su `origin` sea el del lote.
    "  AND (CAST(:only_origin AS text) IS NULL "
    "       OR (jr.origin = CAST(:only_origin AS text) AND jr.loose_requested_at IS NULL)) "
    # Solo se excluye `available`, no los otros dos terminales: un job
    # `available` ya tiene su audio en la pool (D-03), así que "cancelar" ahí
    # sería mentir -- no hay nada que cancelar, la descarga terminó bien. En
    # cambio `failed` sí tiene un efecto real que preservar: retirar una
    # solicitud `failed` es lo que permite volver a pedirla (ver
    # `_FIND_PREVIOUS_FAILURE_SQL`, que filtra `jr.state <> 'cancelled'`), y
    # `cancelled` ya está en el estado que esto escribiría, así que excluirlo
    # sería un no-op disfrazado de regla. Por eso es un solo estado, no los
    # tres terminales.
    "  AND j.state <> 'available' "
    "RETURNING jr.id"
)


async def mark_requester_cancelled(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    only_origin: RequesterOrigin | None = None,
) -> bool:
    """Marca `cancelled` la relación viva de este usuario con el job, si hay una.

    Regla 1: cancelar es poner `job_requester.state = 'cancelled'` **del que
    cancela**, y nunca toca a los demás -- por eso el `WHERE` lleva tanto
    `job_id` como `user_id`.

    Devuelve si había algo que marcar. `False` cubre, sin distinguirlas a
    propósito, tres situaciones: el usuario nunca fue solicitante de este job,
    ya estaba `cancelled` de una retirada anterior (regla 4, idempotencia), o
    el job ya es `available` (ver más abajo). D-83 exige además que "job
    ajeno" / "job inexistente, si `job_id` no se pudo bloquear en
    `lock_job`" no se pueda separar de las otras.

    **El job `available` es un caso aparte, no más idempotencia:** `jr.state`
    sigue siendo `active`/`paused` de verdad (nada escribe
    `RequesterState.FULFILLED` al publicar, ver `models.py`), así que sin este
    filtro el `UPDATE` de arriba *sí* encontraría una fila que marcar y
    `withdraw_request` devolvería `WITHDRAWN` -- un "cancelado" sobre una
    descarga que ya terminó bien y cuyo audio ya está en la pool (D-03). Por
    eso el `AND j.state <> 'available'` no es una condición de idempotencia
    como las otras dos: es la que hace que esta función se niegue a mentir.

    **Cerrado solo en parte (revisión de código, M13; este arreglo):** esto
    deja de "cancelar" un job `available`. Lo que sigue sin existir es la
    escritura de `RequesterState.FULFILLED` en sí -- el worker publica sin
    tocar `job_requester` (`worker.py::_MARK_AVAILABLE_SQL`), así que la fila
    de este solicitante se queda `active` para siempre en vez de pasar a un
    estado cerrado explícito. Esta función ya no se deja engañar por eso, pero
    la fila en sí sigue "viva" según su propio estado; `list_own_downloads`
    compensa por su lado filtrando también el estado del job
    (`_LIST_OWN_DOWNLOADS_SQL`).

    **Y no se cierra desde el worker**, aunque la primera versión de este
    párrafo decía que hacía falta "la transacción de publicación del worker,
    con su propio fencing". La auditoría de M13 lo corrigió: la migración
    `0016` **no concede al worker ningún privilegio sobre `job_requester`**,
    deliberadamente y con el motivo escrito ahí mismo -- la atribución es dato
    privado y el worker no necesita saber quién espera --, y ADR-0003 frontera
    7 lo prohíbe. Quien implementara esa frase al pie de la letra tendría que
    añadir un `GRANT` que rompe la frontera. Si se cierra algún día, es desde
    el lado de la API.
    """
    row = (
        await connection.execute(
            _MARK_REQUESTER_CANCELLED_SQL,
            {
                "job_id": job_id,
                "user_id": user_id,
                "only_origin": None if only_origin is None else only_origin.value,
            },
        )
    ).one_or_none()
    return row is not None


_HAS_LIVE_REQUESTERS_SQL = text(
    "SELECT EXISTS("
    "  SELECT 1 FROM job_requester "
    "  WHERE job_id = :job_id AND state IN ('active', 'paused')"
    ")"
)


async def has_live_requesters(connection: AsyncConnection, *, job_id: uuid.UUID) -> bool:
    """Si queda algún solicitante `active` o `paused` para este job.

    Se llama **después** de `mark_requester_cancelled`, dentro de la misma
    fila bloqueada por `lock_job`: por eso no hace falta su propio `FOR
    UPDATE` -- la sección crítica entera (marcar, contar, decidir) ya corre
    bajo el bloqueo que `lock_job` tomó al principio.
    """
    return bool(
        await connection.scalar(_HAS_LIVE_REQUESTERS_SQL, {"job_id": job_id})
    )


_CANCEL_UNCLAIMED_JOB_SQL = text(
    "UPDATE acquisition_job SET state = 'cancelled', terminal_at = now() "
    "WHERE id = :job_id"
)


async def cancel_unclaimed_job(connection: AsyncConnection, *, job_id: uuid.UUID) -> None:
    """Regla 3, rama "no reclamado": cierra el job sin solicitantes de inmediato.

    Quien llama (`service.py::withdraw_request`) ya comprobó, bajo la fila
    bloqueada por `lock_job`, que el estado es "no reclamado" y que no queda
    ningún solicitante vivo; esta función solo escribe esa decisión, sin
    repetir ninguna de las dos comprobaciones.
    """
    await connection.execute(_CANCEL_UNCLAIMED_JOB_SQL, {"job_id": job_id})


_REQUEST_JOB_CANCELLATION_SQL = text(
    "UPDATE acquisition_job SET cancel_requested = true WHERE id = :job_id"
)


async def request_job_cancellation(
    connection: AsyncConnection, *, job_id: uuid.UUID
) -> None:
    """Regla 3, rama `downloading`: solo levanta la bandera cooperativa.

    **No** pone el job en `cancelled` -- eso lo decide el worker, que es quien
    tiene los temporales (`/data/tmp/jobs/<job_id>`) que borrar antes de poder
    cerrarlo, y quien de verdad puede abortar en un punto de control seguro.
    Escribir `cancelled` desde aquí dejaría un intento a medias sin que nadie
    limpiara detrás.
    """
    await connection.execute(_REQUEST_JOB_CANCELLATION_SQL, {"job_id": job_id})


_RECORD_JOB_EVENT_SQL = text(
    "INSERT INTO job_event (id, job_id, kind, from_state, to_state, detail) "
    "VALUES (:id, :job_id, :kind, :from_state, :to_state, :detail)"
)


async def record_job_event(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    kind: str,
    from_state: JobState | None = None,
    to_state: JobState | None = None,
    detail: str | None = None,
) -> None:
    """Deja constancia en `job_event` (append-only, `0016`) de una transición.

    `detail` es texto libre **sin secretos** (cookies, tokens, URLs firmadas):
    mismo límite que `acquisition_job.failure_reason` (ADR-0005 §11). Esta
    función no lo valida -- confía en quien llama, igual que el resto del
    módulo confía en que `service.py` ya hizo las comprobaciones de dominio
    antes de pedir la escritura.
    """
    await connection.execute(
        _RECORD_JOB_EVENT_SQL,
        {
            "id": uuid.uuid4(),
            "job_id": job_id,
            "kind": kind,
            "from_state": None if from_state is None else from_state.value,
            "to_state": None if to_state is None else to_state.value,
            "detail": detail,
        },
    )


# --- Lecturas para la ruta HTTP de "mis descargas" (M13, ADR-0011 §6) -------


@dataclass(frozen=True, slots=True)
class OwnDownloadSnapshot:
    """Un job tal y como lo puede ver **uno de sus solicitantes**.

    Solo columnas que ya son seguras de mostrar a ese usuario sobre su propia
    relación: ni `requested_by`, ni cuántos solicitantes más tiene el job (D-34,
    D-46, D-83). Quien construye la respuesta HTTP (`routes/downloads.py`) no
    tiene que acordarse de omitirlos -- esta proyección ya no los trae.
    """

    job_id: uuid.UUID
    track_id: uuid.UUID
    variant_key: str
    state: JobState
    phase: JobPhase | None
    bytes_done: int
    bytes_total: int | None
    failure_reason: str | None
    #: Estado de la solicitud **de quien mira**. Con `paused` el job real no se
    #: puede enseñar tal cual (D-233): ver `models.is_paused_by_you`.
    requester_state: RequesterState
    #: Posición de la solicitud propia en la cola (ADR-0028 §5.2). Sólo sirve
    #: para ordenar y numerar la pantalla Downloads (`download_rows`); los
    #: valores por defecto son los de una solicitud suelta sin fecha.
    eff_local_rank: int = -1
    eff_bulk_created_at: datetime | None = None
    eff_bulk_id: uuid.UUID | None = None
    #: `COALESCE(loose_requested_at, requested_at)`.
    queue_requested_at: datetime | None = None
    #: Solicitud `active`, con lote y no suelta: rotar su lote la mueve.
    is_rotatable: bool = False


_JOB_SNAPSHOT_COLUMNS_SQL = (
    "j.id AS job_id, j.track_id, j.variant_key, j.state, j.phase, "
    "j.bytes_done, j.bytes_total, j.failure_reason, jr.state AS requester_state, "
    "jr.eff_local_rank, jr.eff_bulk_created_at, jr.eff_bulk_id, "
    "COALESCE(jr.loose_requested_at, jr.requested_at) AS queue_requested_at, "
    "(jr.state = 'active' AND jr.eff_bulk_id IS NOT NULL "
    " AND jr.loose_requested_at IS NULL) AS is_rotatable"
)


def _own_download_snapshot(row: object) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=row.job_id,  # type: ignore[attr-defined]
        track_id=row.track_id,  # type: ignore[attr-defined]
        variant_key=row.variant_key,  # type: ignore[attr-defined]
        state=JobState(row.state),  # type: ignore[attr-defined]
        phase=JobPhase(row.phase) if row.phase else None,  # type: ignore[attr-defined]
        bytes_done=row.bytes_done,  # type: ignore[attr-defined]
        bytes_total=row.bytes_total,  # type: ignore[attr-defined]
        failure_reason=row.failure_reason,  # type: ignore[attr-defined]
        requester_state=RequesterState(row.requester_state),  # type: ignore[attr-defined]
        eff_local_rank=row.eff_local_rank,  # type: ignore[attr-defined]
        eff_bulk_created_at=row.eff_bulk_created_at,  # type: ignore[attr-defined]
        eff_bulk_id=row.eff_bulk_id,  # type: ignore[attr-defined]
        queue_requested_at=row.queue_requested_at,  # type: ignore[attr-defined]
        is_rotatable=row.is_rotatable,  # type: ignore[attr-defined]
    )


_READ_OWN_DOWNLOAD_SQL = text(
    f"SELECT {_JOB_SNAPSHOT_COLUMNS_SQL} "
    "FROM acquisition_job j "
    "JOIN job_requester jr ON jr.job_id = j.id "
    "WHERE j.id = :job_id AND jr.user_id = :user_id "
    "  AND jr.state IN ('active', 'paused')"
)


async def read_own_download(
    connection: AsyncConnection, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> OwnDownloadSnapshot | None:
    """El estado actual de un job, **si `user_id` es uno de sus solicitantes
    vivos**, o `None` en cualquier otro caso.

    `user_id` es obligatorio y sin valor por defecto a propósito (mismo
    patrón que el hallazgo M11-7 en `matching/store.read_dossier` y
    `read_state`): la versión anterior de esta función confiaba en que quien
    llamara ya había comprobado la pertenencia, y eso es exactamente lo que
    la convertía en un primitivo de IDOR en cuanto alguien la reutilizara con
    un `job_id` que viniera del cliente sin repetir esa comprobación. Pedirlo
    en la firma hace que olvidarlo sea un error de tipos, no un descuido.

    El `JOIN` con `job_requester` filtrando por `(job_id, user_id)` con
    estado `active`/`paused` es la relación "viva" (m13-download.md §6.2):
    así "no es mío" y "no existe" quedan indistinguibles **por construcción**
    -- ambos devuelven `None` -- y no por disciplina de quien llama (D-83).
    """
    row = (
        await connection.execute(
            _READ_OWN_DOWNLOAD_SQL, {"job_id": job_id, "user_id": user_id}
        )
    ).one_or_none()
    return None if row is None else _own_download_snapshot(row)


_LIST_OWN_DOWNLOADS_SQL = text(
    f"SELECT {_JOB_SNAPSHOT_COLUMNS_SQL} "
    "FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "WHERE jr.user_id = :user_id AND jr.state IN ('active', 'paused') "
    f"  AND j.state NOT IN ({TERMINAL_STATES_SQL}) "
    "ORDER BY jr.requested_at ASC"
)


async def list_own_downloads(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> list[OwnDownloadSnapshot]:
    """Las solicitudes **vivas** de este usuario sobre un job **no terminal**, y
    solo las suyas.

    El filtro `jr.user_id = :user_id` es la frontera de aislamiento (D-83):
    esta consulta no tiene ningún camino para devolver la fila de otro
    usuario, ni aunque comparta el mismo job. `ix_job_requester_user` (`0016`)
    es exactamente el índice pensado para esta consulta -- "la consulta de
    «mis descargas»", dice su comentario de migración.

    No incluye `cancelled`: es una relación ya cerrada por quien la pidió.
    Tampoco incluye un `job` ya terminal (`available`/`failed`/`cancelled`,
    `TERMINAL_STATES_SQL`) aunque `jr.state` siguiera en `active`/`paused` --
    mismo criterio que ya aplican `_COUNT_ACTIVE_REQUESTS_SQL` y
    `_FIND_OWN_ACTIVE_JOB_STATES_SQL`, y por el mismo motivo: nada escribe hoy
    `RequesterState.FULFILLED` cuando el worker publica (ver el comentario de
    `RequesterState` en `models.py`), así que sin este segundo filtro una
    descarga ya terminada se quedaría listada **para siempre** -- justo lo
    que este docstring, antes de este arreglo, afirmaba que no pasaba sin que
    la consulta lo garantizara. Esta colección es la de polling de lo que
    todavía importa seguir mirando, no un historial (fuera de alcance de M13;
    ver `m13-download.md` §2).
    """
    rows = (
        await connection.execute(_LIST_OWN_DOWNLOADS_SQL, {"user_id": user_id})
    ).all()
    return [_own_download_snapshot(row) for row in rows]


@dataclass(frozen=True, slots=True)
class JobAttempts:
    """Los intentos de un job vistos en una foto de la base.

    `latest` es el mayor `attempt_no` (abierto o cerrado); `open` es el mayor
    de los que aún no tienen `ended_at`, o `None` si todos están cerrados.
    """

    latest: int
    open: int | None


_READ_JOB_ATTEMPTS_SQL = text(
    "SELECT job_id, MAX(attempt_no) AS latest, "
    "  MAX(attempt_no) FILTER (WHERE ended_at IS NULL) AS open_attempt "
    "FROM job_attempt WHERE job_id = ANY(:job_ids) GROUP BY job_id"
)


async def read_job_attempts(
    connection: AsyncConnection, *, job_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, JobAttempts]:
    """Los intentos de cada job; sin entrada si no tiene ninguno. Es estado de
    la base: quien lo usa para validar un aviso de progreso en memoria lo lee
    en la misma foto que el resto (M19 S7a1, SA-1).

    El intento **abierto** es el que el worker está ejecutando: entre el claim
    (`state = 'downloading'`) y el `INSERT` del intento nuevo el `MAX` todavía
    sería el del intento anterior (R8-1). Un intento que el reaper dejó sin
    cerrar (no escribe `ended_at`) sigue contando como abierto, pero el nuevo
    tiene un `attempt_no` mayor y gana.
    """
    if not job_ids:
        return {}
    rows = (await connection.execute(_READ_JOB_ATTEMPTS_SQL, {"job_ids": list(job_ids)})).all()
    return {
        row.job_id: JobAttempts(latest=row.latest, open=row.open_attempt) for row in rows
    }


@dataclass(frozen=True, slots=True)
class FailedJob:
    """Un job `failed` visto por uno de sus solicitantes no cancelados."""

    snapshot: OwnDownloadSnapshot
    failure_class: str | None


# Misma relación que `_FIND_OWN_PREVIOUS_FAILURES_SQL` (`jr.state <> 'cancelled'`,
# `j.state = 'failed'`): lo que ya cuenta como «fallo previo» de este usuario.
# Un "Try again" cierra las solicitudes propias del `failed` y crea un job nuevo,
# así que el fallo viejo sale de aquí por la exclusión de `cancelled`.
# La cota es: no se lista un fallo si la pista ya es reproducible
# (`audio_asset.state = 'available'`, la misma regla de
# `catalog/availability.py`); sin cota de tiempo propia -- un job `failed`
# vive lo que viva el job, y los items fallidos caen con la purga de su lote.
# `DISTINCT ON` deja el fallo más reciente por `(track, variant)`.
_LIST_OWN_FAILED_JOBS_SQL = text(
    f"SELECT DISTINCT ON (j.track_id, j.variant_key) {_JOB_SNAPSHOT_COLUMNS_SQL}, "
    "j.failure_class "
    "FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "WHERE jr.user_id = :user_id AND jr.state <> 'cancelled' AND j.state = 'failed' "
    "  AND NOT EXISTS ("
    "    SELECT 1 FROM track_asset ta JOIN audio_asset a ON a.id = ta.asset_id "
    "    WHERE ta.track_id = j.track_id AND a.state = 'available') "
    "ORDER BY j.track_id, j.variant_key, j.created_at DESC, j.id"
)


async def list_own_failed_jobs(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> list[FailedJob]:
    """Los fallos propios de este usuario que `list_own_downloads` no trae.

    El filtro `jr.user_id = :user_id` es la frontera de D-83, igual que allí.
    """
    rows = (
        await connection.execute(_LIST_OWN_FAILED_JOBS_SQL, {"user_id": user_id})
    ).all()
    return [
        FailedJob(snapshot=_own_download_snapshot(row), failure_class=row.failure_class)
        for row in rows
    ]


# --- Lecturas por lote para la proyección de catálogo (M13, ADR-0011 §10.2) -
#
# `routes/catalog.py::_track_list_item_body` necesita, por pista, el paso 3
# (`own_active_job_phase`) y el paso 4 (`own_last_attempt_failed`) de la
# escalera de precedencia. Un álbum tiene N pistas, así que estas dos
# funciones se piden **una vez por petición**, con los `track_id` de todas
# las pistas del álbum a la vez -- nunca una vez por fila -- siguiendo el
# mismo criterio que ya aplica la consulta de permisos de esa misma ruta
# (commit `0cf276e`) y el mismo patrón de lote que
# `catalog/availability.py::load_track_availability`.


@dataclass(frozen=True, slots=True)
class OwnActiveJob:
    job_id: uuid.UUID
    state: JobState
    phase: JobPhase | None
    progress: OwnJobProgress
    #: Estado de la solicitud propia; `paused` oculta el estado real (D-233).
    requester_state: RequesterState = RequesterState.ACTIVE
    #: La solicitud propia está `active`, pertenece a un lote (`eff_bulk_id`) y
    #: no es suelta (`loose_requested_at`): rotar su lote la mueve (ADR-0028 §6).
    is_rotatable: bool = False

    @property
    def visible_state(self) -> JobState:
        """El estado que ve el solicitante: `queued` si está «Paused by you»."""
        return JobState.QUEUED if is_paused_by_you(self.requester_state, self.state) else self.state


_FIND_OWN_ACTIVE_JOB_STATES_SQL = text(
    "SELECT j.id AS job_id, j.track_id, j.state, j.phase, j.bytes_done, j.bytes_total, "
    "  jr.state AS requester_state, "
    "  (jr.state = 'active' AND jr.eff_bulk_id IS NOT NULL "
    "   AND jr.loose_requested_at IS NULL) AS is_rotatable "
    "FROM acquisition_job j "
    "JOIN job_requester jr ON jr.job_id = j.id "
    "WHERE jr.user_id = :user_id AND jr.state IN ('active', 'paused') "
    "  AND j.track_id = ANY(:track_ids) "
    f"  AND j.state NOT IN ({TERMINAL_STATES_SQL})"
)


async def find_own_active_jobs(
    connection: AsyncConnection, *, user_id: uuid.UUID, track_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, OwnActiveJob]:
    """El job no terminal propio (estado y bytes), por pista, para un lote de pistas.

    Los bytes viajan en la **misma** consulta que el estado: la fila de lista
    los necesita junto con la fase y una segunda lectura sería un N+1 evitable.

    `jr.state IN ('active', 'paused')` es el mismo criterio de "solicitante
    vivo" que ya usan `_FIND_LIVE_REQUESTER_SQL`/`LIVE_REQUESTER_STATES` y
    `list_own_downloads` -- no se inventa uno distinto aquí. Combinado con
    `jr.user_id = :user_id`, es la frontera de aislamiento (D-83): un job
    activo cuyos únicos solicitantes vivos sean *otros* usuarios no produce
    ninguna fila para este `user_id`, y su ausencia en el `dict` resultante es
    -- para quien llama -- indistinguible de "no hay ningún job para esta
    pista". Eso es exactamente lo que pide el docstring de
    `RowAvailabilityInputs.own_active_job_phase`: los dos casos valen `None`.

    No reutiliza `list_own_downloads`: esa consulta trae **todas** las
    descargas vivas del usuario (pensada para el endpoint de
    resincronización, que sí necesita el total), y aquí el conjunto de
    interés -- los `track_id` de un álbum concreto -- ya se conoce de
    antemano y es pequeño. Acotar con `track_id IN (...)` evita traer y
    descartar en Python el resto de descargas del usuario que no tienen nada
    que ver con este álbum; `list_own_downloads` no acota por pista porque no
    tiene por qué.

    A lo sumo una fila por `track_id`: lo impone el único parcial
    `ux_acquisition_job_active_per_variant` (como ya aprovecha `find_live_job`)
    combinado con que, en M13, el `variant_key` de cualquier job de una pista
    es siempre el propio de esa pista (`track_variant_key`) -- no hay pick de
    fuente todavía que permita más de un job vivo por pista.
    """
    if not track_ids:
        return {}
    rows = (
        await connection.execute(
            _FIND_OWN_ACTIVE_JOB_STATES_SQL,
            {"user_id": user_id, "track_ids": list(track_ids)},
        )
    ).all()
    return {
        row.track_id: OwnActiveJob(
            job_id=row.job_id,
            state=JobState(row.state),
            phase=JobPhase(row.phase) if row.phase else None,
            progress=OwnJobProgress(bytes_done=row.bytes_done, bytes_total=row.bytes_total),
            requester_state=RequesterState(row.requester_state),
            is_rotatable=row.is_rotatable,
        )
        for row in rows
    }


_FIND_OWN_PREVIOUS_FAILURES_SQL = text(
    "SELECT DISTINCT j.track_id FROM acquisition_job j "
    "JOIN job_requester jr ON jr.job_id = j.id "
    "WHERE j.track_id = ANY(:track_ids) AND j.state = 'failed' "
    "  AND jr.user_id = :user_id AND jr.state <> 'cancelled'"
)


async def find_own_previous_failures(
    connection: AsyncConnection, *, user_id: uuid.UUID, track_ids: Sequence[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """Qué pistas de un lote tienen, para este usuario, un `failed` previo sin retirar.

    Versión por lote de `find_previous_failure`, con la misma exclusión de
    `jr.state = 'cancelled'` (regla del §8: cancelar es "ya no me interesa",
    y la política de `on_failed` de este usuario es sobre lo que sigue
    abierto para él). Un reintento ("Try again") crea un job nuevo y cierra
    antes las solicitudes propias del `failed` (`close_own_failed_requests`),
    así que ese fallo deja de contarse por la exclusión de `cancelled`.

    No filtra por `variant_key`: en M13 el `variant_key` de cualquier job de
    un `track_id` es siempre el propio de esa pista (no hay pick de fuente
    todavía, igual que en `find_own_active_jobs`), así que acotar solo
    por `track_id` es equivalente a acotar por `(track_id, variant_key)` y
    evita tener que mandar también los `variant_key` de cada pista del lote.
    """
    if not track_ids:
        return frozenset()
    rows = (
        await connection.execute(
            _FIND_OWN_PREVIOUS_FAILURES_SQL,
            {"user_id": user_id, "track_ids": list(track_ids)},
        )
    ).all()
    return frozenset(row.track_id for row in rows)


# --- Texto de espera de Downloads (M15 S8b, ADR-0028 §5 U10) ---------------


@dataclass(frozen=True, slots=True)
class InstanceWaitState:
    """Lo que `queue_wait` necesita saber de la instancia, leído una vez.

    Sólo booleanos y un entero propio: nada que cuantifique o identifique a otros
    usuarios (ADR-0005 §5.8). Por defecto, la instancia sin pausa ni freno y sin
    descargas propias en curso.
    """

    is_admin_paused: bool = False
    #: `brake_until > now()`: el planificador no arranca nada.
    is_brake_active: bool = False
    #: Freno terminado pero con escalada vigente: `cap` vale 1 (D-236).
    is_recovering: bool = False
    #: Jobs propios `downloading`/`validating` con solicitud `active`.
    own_in_flight: int = 0
    #: `max(1, floor(cap * per_user_slot_share))`, con `cap` como en `0037`.
    per_user_cap: int = 1

    @property
    def is_at_own_limit(self) -> bool:
        return self.own_in_flight >= self.per_user_cap


# Replica de `0037_download_scheduler_claim`: el olvido perezoso de la escalada
# (paso 2), la pausa de instancia y el freno activo (paso 3) y `per_user_cap`.
# Si el olvido ya procede pero nadie ha reclamado aún, el freno cuenta como
# apagado, igual que haría el planificador al reclamar. Reloj: `now()` de la base.
_READ_INSTANCE_WAIT_STATE_SQL = text(
    """
    WITH state AS (
        SELECT
            scheduler.admin_paused_at IS NOT NULL AS is_admin_paused,
            COALESCE(scheduler.brake_until > now(), false) AS is_brake_active,
            (
                scheduler.brake_level > 0
                AND NOT COALESCE(
                    scheduler.brake_until <= now()
                    AND now() - greatest(scheduler.brake_until, scheduler.last_signal_at)
                        >= make_interval(secs => scheduler.brake_decay_s),
                    false
                )
            ) AS is_recovering,
            scheduler.max_parallel_jobs,
            scheduler.per_user_slot_share
        FROM public.acquisition_scheduler AS scheduler
        WHERE scheduler.id = 1
    )
    SELECT
        state.is_admin_paused,
        state.is_brake_active,
        state.is_recovering,
        greatest(1, floor(
            (CASE WHEN state.is_recovering THEN 1 ELSE state.max_parallel_jobs END)
            * state.per_user_slot_share
        ))::integer AS per_user_cap,
        (
            SELECT count(*)
            FROM public.job_requester AS requester
            JOIN public.acquisition_job AS job ON job.id = requester.job_id
            WHERE requester.user_id = :user_id
              AND requester.state = 'active'
              AND job.state IN ('downloading', 'validating')
              AND job.admin_priority IS NULL
        )::integer AS own_in_flight
    FROM state
    """
)


async def read_instance_wait_state(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> InstanceWaitState:
    """Una sola lectura por petición, no una por fila."""
    row = (await connection.execute(_READ_INSTANCE_WAIT_STATE_SQL, {"user_id": user_id})).one_or_none()
    if row is None:
        return InstanceWaitState()
    return InstanceWaitState(
        is_admin_paused=row.is_admin_paused,
        is_brake_active=row.is_brake_active,
        is_recovering=row.is_recovering,
        own_in_flight=row.own_in_flight,
        per_user_cap=row.per_user_cap,
    )
