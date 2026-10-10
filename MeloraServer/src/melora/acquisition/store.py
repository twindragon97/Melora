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
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.models import JobState, RequesterOrigin
from melora.data.advisory_lock import _acquire_advisory_xact_lock
from melora.platform.errors import DatabaseUnavailableError

#: Mismo predicado, con los mismos tres valores, que el índice único parcial
#: `ux_acquisition_job_active_per_variant` de la migración `0016`. Tiene que
#: coincidir con el que ve Postgres para que el planificador infiera el mismo
#: índice en el `ON CONFLICT` de `create_job_if_absent`; si algún día cambian
#: los estados terminales, los dos sitios se desincronizan en silencio, así
#: que **no** se reconstruye desde `TERMINAL_STATES` en tiempo de ejecución --
#: habría que tocar la migración (que no se puede alterar retroactivamente)
#: y esta cadena a la vez, a mano, y que lo note quien lo cambie.
_TERMINAL_STATES_SQL = "'available', 'failed', 'cancelled'"


#: Clave 5 del registro central (`docs/specifications/advisory-lock-keys.md`):
#: serializa, por usuario, el contar-comparar-insertar de la cuota de
#: solicitudes activas (ADR-0005 §5.7).
_ACTIVE_REQUEST_QUOTA_LOCK_CLASSID = 5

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

    Reutiliza `_acquire_advisory_xact_lock` (`data/advisory_lock.py`) -- el
    mismo `SET LOCAL lock_timeout` + traducción de `55P03` que ya usan las
    claves 1 y 2 -- en vez de reimplementar la mecánica: el registro central
    de claves es la única fuente de verdad sobre cómo se toma un advisory
    lock en este proyecto, y duplicarla la desincronizaría en silencio si
    cambia. No se define un `*LockTimeoutError` propio para la clave 5:
    agotar el `lock_timeout` sigue siendo un `DBAPIError` (subclase de
    `SQLAlchemyError`), que el `except SQLAlchemyError` general de
    `service.py` ya traduce a `DatabaseUnavailableError` -- un fallo
    explícito y observable, que es lo único que la regla 4 del registro
    exige; no hace falta un tipo más específico fuera del alcance de este
    arreglo.
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=_ACTIVE_REQUEST_QUOTA_LOCK_CLASSID,
        objid=_active_request_quota_lock_objid(user_id),
        lock_timeout_ms=_ACTIVE_REQUEST_QUOTA_LOCK_TIMEOUT_MS,
        timeout_error_type=DatabaseUnavailableError,
        timeout_message=(
            "No se pudo obtener el advisory lock de cuota de solicitudes "
            "activas (classid=5) dentro de "
            f"{_ACTIVE_REQUEST_QUOTA_LOCK_TIMEOUT_MS} ms."
        ),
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


_FIND_LIVE_JOB_SQL = text(
    "SELECT id, state FROM acquisition_job "
    "WHERE track_id = :track_id AND variant_key = :variant_key "
    f"AND state NOT IN ({_TERMINAL_STATES_SQL})"
)


async def find_live_job(
    connection: AsyncConnection, *, track_id: uuid.UUID, variant_key: str
) -> LiveJob | None:
    """El job no terminal de esta variante, si lo hay.

    A lo sumo una fila: lo impone el índice único parcial de `0016`, no esta
    consulta.
    """
    row = (
        await connection.execute(
            _FIND_LIVE_JOB_SQL, {"track_id": track_id, "variant_key": variant_key}
        )
    ).one_or_none()
    return None if row is None else LiveJob(id=row.id, state=JobState(row.state))


_FIND_LIVE_REQUESTER_SQL = text(
    "SELECT id FROM job_requester "
    "WHERE job_id = :job_id AND user_id = :user_id AND state IN ('active', 'paused')"
)


async def has_live_requester(
    connection: AsyncConnection, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Si este usuario ya es solicitante vivo (`active`/`paused`) de este job.

    Es la comprobación que hace que repetir la misma petición no cuente
    contra la cuota ni añada una fila: §3 exige que el pipeline entero sea
    idempotente, no solo la comprobación de la pool.
    """
    row = (
        await connection.execute(
            _FIND_LIVE_REQUESTER_SQL, {"job_id": job_id, "user_id": user_id}
        )
    ).one_or_none()
    return row is not None


_COUNT_ACTIVE_REQUESTS_SQL = text(
    "SELECT count(*) FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "WHERE jr.user_id = :user_id AND jr.state = 'active' "
    f"AND j.state NOT IN ({_TERMINAL_STATES_SQL})"
)


async def count_active_requests(connection: AsyncConnection, *, user_id: uuid.UUID) -> int:
    """Cuántas solicitudes **activas** tiene ya este usuario (ADR-0005 §5.7).

    Ni diferidas (M14, no existen todavía) ni históricas (`fulfilled`,
    `cancelled`, o un job ya terminal) cuentan: la tabla de §5.7 las excluye
    explícitamente.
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
_CREATE_JOB_SQL = text(
    "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
    "VALUES (:id, :track_id, :variant_key, 'requested') "
    "ON CONFLICT (track_id, variant_key) "
    f"WHERE state NOT IN ({_TERMINAL_STATES_SQL}) "
    "DO NOTHING "
    "RETURNING id"
)


async def create_job_if_absent(
    connection: AsyncConnection, *, track_id: uuid.UUID, variant_key: str
) -> uuid.UUID | None:
    """Crea el job en `requested`, o `None` si otra transacción ganó la carrera.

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


_RETRY_FAILED_JOB_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'queued', attempts = 0, next_attempt_at = NULL, "
    "  failure_class = NULL, failure_reason = NULL, terminal_at = NULL, "
    "  lease_recoveries = 0, cancel_requested = false, "
    "  bytes_done = 0, bytes_total = NULL, progress_updated_at = NULL, "
    "  locked_by = NULL, lease_expires_at = NULL, first_eligible_at = now() "
    "WHERE id = :job_id AND state = 'failed'"
)


async def retry_failed_job(connection: AsyncConnection, *, job_id: uuid.UUID) -> None:
    """Reencola un job `failed` (ADR-0005 §8): mismo job, `attempts = 0`.

    Un job nuevo no se crea -- reutilizar el que ya existe es lo que el ADR
    llama "reencolar", y es correcto porque en ese instante **no** hay ningún
    otro job no terminal para esta variante (si lo hubiera, `find_live_job` lo
    habría encontrado antes y el pipeline nunca llega aquí).
    """
    await connection.execute(_RETRY_FAILED_JOB_SQL, {"job_id": job_id})


#: Adjuntar o reactivar un solicitante (ADR-0005 §3, paso 5/6). El predicado
#: del `ON CONFLICT` tiene que coincidir con `ux_job_requester_live` (`0016`),
#: por el mismo motivo que `_CREATE_JOB_SQL`.
#:
#: `DO UPDATE` y no `DO NOTHING`: cuando la fila en conflicto está `paused`,
#: reactivarla a `active` es el efecto que se busca (un usuario que reanuda
#: pidiendo otra vez). Cuando ya está `active`, la actualización no cambia
#: nada observable, pero sigue sin añadir una fila -- que es lo único que la
#: idempotencia exige.
_ATTACH_REQUESTER_SQL = text(
    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
    "VALUES (:id, :job_id, :user_id, :origin, 'active') "
    "ON CONFLICT (job_id, user_id) WHERE state IN ('active', 'paused') "
    "DO UPDATE SET state = 'active', resolved_at = NULL "
    "RETURNING id"
)


async def attach_requester(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    origin: RequesterOrigin,
) -> uuid.UUID:
    """Adjunta a este usuario como solicitante del job, o reactiva el que ya tenía.

    Si el usuario tenía una fila `cancelled` o `fulfilled` para este mismo
    job -- un interés anterior que ya se cerró --, el `ON CONFLICT` no la
    cubre (están fuera del índice parcial) y esto inserta una fila **nueva**:
    es un interés distinto, no la reactivación del viejo (ADR-0005 §7,
    "cancelar/volver a pedir").
    """
    row = (
        await connection.execute(
            _ATTACH_REQUESTER_SQL,
            {
                "id": uuid.uuid4(),
                "job_id": job_id,
                "user_id": user_id,
                "origin": origin.value,
            },
        )
    ).one()
    return row.id
