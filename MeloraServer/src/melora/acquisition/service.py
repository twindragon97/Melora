"""El pipeline único de admisión, `EnsureAvailability` (ADR-0005 §3), y la
retirada de la solicitud propia (D-35, ADR-0005 §7).

Punto de entrada único para pedir disponibilidad de audio. M13 implementa las
etapas E1-E3 que le tocan a la admisión -- identidad confirmada y vigente,
pool, cuota, política ante un `failed` previo, convergencia, creación -- y
**nada más**: ni el "si no hay identidad, lánzala" de E1 (el pick de
identidad sin job, ADR-0001 §5 -- aquí la ausencia de identidad se rechaza,
no se resuelve), ni E4 (pick de fuente, del worker), ni lote (M14), ni
`NOTIFY` hacia un worker que todavía no existe (ver el docstring de
`ensure_playable` sobre esto último). `withdraw_request` añade la mitad
inversa -- reglas 1-4 de §7, que cancelar el interés de un usuario pide --
sin tocar la cancelación administrativa global (regla 5, M24c), la
devolución de coste (regla 6, M15) ni los lotes (reglas 7-8, M14).

### Por qué el orden de código no es literalmente el orden de pasos del ADR

ADR-0005 §3 numera: 1 autorización, 2 pool, 3 cuota, 4 política ante `failed`,
5 convergencia, 6 crear si no había, 7 lote, 8 `NOTIFY`. Este módulo no hace
la autorización (la hace la ruta HTTP) ni el lote (M14), toma el advisory
lock de la clave 5 (`store.lock_active_request_quota`) como primera sentencia
de la transacción -- antes incluso del paso 2, para que la serialización por
usuario cubra la decisión entera (ADR-0005 §5.7) --, y antepone una
comprobación que el ADR no numera por separado: **si este usuario ya es
solicitante `active` del job que hay para esta variante, se devuelve ese job
sin mirar cuota ni política de fallo**. Un solicitante `paused` queda fuera
de este atajo a propósito (H5): no es la misma petición repetida, es una
reanudación, y tiene que atravesar la cuota como cualquier otra admisión.

Dentro de los pasos que sí numera el ADR, el paso 4 (política ante un
`failed` previo de *este* usuario) se evalúa **antes** del paso 5
(convergencia), aunque haya o no un job vivo de otro usuario para la misma
variante: un job vivo ajeno no es "este usuario ya está dentro" -- eso ya lo
filtró el atajo de arriba --, así que no puede saltarse la política de
`on_failed` de este usuario. Sin este orden, `on_failed = skip` se ignoraría
en silencio cada vez que alguien más ya hubiera reencolado la misma variante,
adjuntando a este usuario a un reintento que su propia política decía evitar.

Es necesario para que la **idempotencia** que el propio §3 exige como
invariante del pipeline entero ("repetir la misma petición devuelve siempre
el mismo `job_id` y no añade filas") se sostenga también para un usuario que
ya está en su cuota: sin este atajo, repetir una petición que ya tenía
concedida se rechazaría por cuota la segunda vez, que es exactamente el
defecto que D-84 ya corrigió una vez (pool antes que cuota, por el mismo
motivo). Dicho de otro modo: la cuota tiene que gatear **peticiones nuevas**,
no la lectura repetida de una que ya existe. Es una decisión de este
implementador, no una cita literal del ADR, y se señala en el informe de M13
para que se revise.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store, own_pause, store
from melora.acquisition.models import JobState, OwnJobProgress, RequesterOrigin, RequesterState
from melora.acquisition.progress_projection import (
    live_progress_of_own_jobs,
    read_attempts_of_cached_jobs,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.data.versioned_read import versioned_read
from melora.matching import store as matching_store
from melora.platform.errors import DatabaseUnavailableError, MeloraError
from melora.platform.live_track import lock_live_track_id
from melora.realtime.progress_cache import ProgressCache


class TrackNotFoundError(MeloraError):
    """No existe ninguna pista con este `track_id`."""


class VariantKeyMismatchError(MeloraError):
    """El `variant_key` pedido no es el de la pista.

    ADR-0001 §3: cada `Track` **es** una variante, así que su `variant_key`
    está fijado desde que se creó. Un valor distinto no es "otra variante
    válida de la misma pista" -- eso sería otra fila de `Track` con su propio
    `track_id` -- es una llamada con datos que no concuerdan entre sí.

    No es una etapa del pipeline (no es E1, ni ninguna otra): es una
    comprobación de coherencia de los propios argumentos de la llamada,
    independiente de si hay o no identidad confirmada. Antes el docstring de
    `ensure_playable` la llamaba "E1 (validación)", y esa etiqueta es
    precisamente lo que tapaba que la E1 real -- identidad confirmada y
    vigente, ADR-0005 §3 -- no existiera. Ver `TrackIdentityNotConfirmedError`.
    """


class TrackIdentityNotConfirmedError(MeloraError):
    """E1 (ADR-0005 §3): esta pista no tiene todavía un mapeo confirmado.

    La identidad confirmada vive en `track_recording` (ADR-0001 §5.1); un
    `CandidateMatch` sin resolver vive en `match_candidate`, que es otra
    tabla y **no** es identidad -- el ADR dice expresamente que "un
    `CandidateMatch` no puede entrar en el pipeline". Sin esta comprobación
    se admitiría un job sin ningún `video_id` que el worker pudiera
    descargar, y en M13 no hay ningún camino que ejecute la escalera de
    identidad (ADR-0001 §5) desde dentro de un job ya admitido.

    M13 no implementa la rama contraria del ADR ("si no hay identidad,
    lánzala": el pick de identidad sin job, `NEEDS_PICK`) -- eso pertenece a
    ADR-0001 §5 y queda fuera de este arreglo. Por ahora, rechazar de forma
    explícita es preferible a admitir un job que nace roto.
    """


class ActiveRequestQuotaExceededError(MeloraError):
    """El usuario ya está en su límite de solicitudes activas (D-57).

    Lleva el límite y el recuento porque ADR-0005 §5.7 exige "un rechazo
    explícito con motivo y con el número de huecos libres", nunca un rechazo
    mudo.
    """

    def __init__(self, *, limit: int, active: int) -> None:
        super().__init__(
            f"Límite de solicitudes activas alcanzado: {active}/{limit}."
        )
        self.limit = limit
        self.active = active


class OnFailedPolicy(StrEnum):
    """Qué hacer si esta variante ya tiene, para este usuario, un job `failed`.

    ADR-0005 §3 paso 4 y §8. `SKIP` es el valor por defecto de la admisión
    normal; `RETRY` es el reintento explícito ("Try again").
    """

    SKIP = "skip"
    RETRY = "retry"


class EnsureOutcome(StrEnum):
    """En qué quedó la petición. No es el estado del job: es lo que el
    pipeline hizo con la petición, que es la pregunta que hace quien llama.
    """

    #: `Track.availability = available`. Sin job, sin solicitud, sin cuota.
    ALREADY_IN_POOL = "already_in_pool"
    #: Hay un job (nuevo, reencolado, o ya existente) y este usuario es
    #: solicitante suyo, ya fuera antes de esta llamada o a partir de ella.
    ACCEPTED = "accepted"
    #: `on_failed = skip` sobre un `failed` previo de este usuario: no se creó
    #: nada. `job_id` apunta al job fallido, para que quien llama pueda
    #: mostrar el motivo sin otra consulta.
    PREVIOUS_FAILURE_SKIPPED = "previous_failure_skipped"


class WithdrawOutcome(StrEnum):
    """En qué quedó una retirada (`withdraw_request`, D-35, ADR-0005 §7).

    Solo dos valores, y a propósito **no** distinguen "esto no era tuyo" de
    "esto no existe" de "ya lo habías retirado antes": D-83 exige que esas
    tres situaciones sean indistinguibles para quien llama, y separarlas aquí
    -- aunque fuera solo para que `service.py` las devolviera iguales después
    -- dejaría la puerta abierta a que una capa futura (la ruta HTTP) las
    tratara distinto sin darse cuenta. Ver el docstring de `withdraw_request`.
    """

    #: Había una relación viva (`active`/`paused`) de este usuario con el job,
    #: y se cerró. El job pudo seguir vivo (para otros), pasar a `cancelled`,
    #: o quedarse igual (`cancel_requested` o sin tocar, según la regla 3).
    WITHDRAWN = "withdrawn"
    #: Nada que retirar: el job no existe, no es de este usuario, o este
    #: usuario ya lo había retirado. Las tres colapsan en el mismo resultado.
    NOTHING_TO_WITHDRAW = "nothing_to_withdraw"


@dataclass(frozen=True, slots=True)
class EnsuredAvailability:
    """El resultado de `ensure_playable`.

    `track_id` es la identidad **vigente** que E1 resolvió (ADR-0001 §9), no
    necesariamente el `track_id` que se pasó como argumento: si esa pista
    estaba fusionada (`merged_into_id`), aquí se devuelve la superviviente, y
    `job_id`/`job_state` son los de **su** job -- la petición convergió ahí,
    no se admitió nada bajo la identidad muerta. Quien llama tiene que
    comparar este campo con el `track_id` que envió para saber si ocurrió esa
    convergencia (por ejemplo, para refrescar una fila de UI que todavía
    apunta a la pista fusionada hacia la que ahora es la vigente).
    """

    outcome: EnsureOutcome
    track_id: uuid.UUID
    #: `None` solo cuando `outcome` es `ALREADY_IN_POOL`.
    job_id: uuid.UUID | None
    job_state: JobState | None
    #: **Añadido para la ruta HTTP de M13** (no estaba en la versión que
    #: entregó la revisión anterior de este módulo). `EnsureOutcome.ACCEPTED`
    #: por sí solo no basta para que `routes/downloads.py` elija entre `200`
    #: y `201` (ADR-0011 §4a): cubre a la vez "se creó una fila nueva",
    #: "nos adjuntamos al job vivo de otro", "repetimos sobre nuestro propio
    #: job ya admitido" y "creamos un job nuevo tras un `failed` con `on_failed=retry`", y
    #: las cuatro devuelven el mismo `job_state` posible (`REQUESTED`, con un
    #: worker que todavía no reclama nada, todo se queda ahí). Sin esta
    #: bandera la ruta HTTP tendría que adivinar, y adivinar es justo lo que
    #: `.claude/rules/code-style.md` prohíbe. `True` en dos ramas únicamente:
    #: `store.create_job_if_absent` devolvió una fila de verdad (también tras
    #: un `failed` propio con `on_failed=retry`, donde se cierra el fallo
    #: viejo y se crea un job nuevo: ADR-0005, enmienda 2026-11-11).
    #: `False` en cualquier otro caso: ya estaba en la pool, ya éramos
    #: solicitante activo, `failed` con `skip`, o convergencia sobre un job
    #: vivo (propio o ajeno, incluida la carrera perdida).
    created: bool


@dataclass(frozen=True, slots=True)
class OwnDownloadSources:
    """Las cuatro fuentes de `GET /me/downloads` (M14 S8), todas filtradas por
    el usuario que pregunta. Quien las fusiona es
    `interfaces/http/download_rows.py::merge_download_rows`.
    """

    #: Leída la primera, en la misma transacción que las cuatro listas.
    version: int
    live_jobs: list[store.OwnDownloadSnapshot]
    batch_items: list[bulk_store.BulkItemSnapshot]
    open_picks: list[matching_store.OpenPick]
    failed_jobs: list[store.FailedJob]
    #: Intentos de los jobs de `live_jobs` con aviso en la caché, misma foto.
    attempts: Mapping[uuid.UUID, store.JobAttempts] = field(default_factory=dict)
    #: Una lectura de la instancia por petición, para `queue_wait` de todas las filas.
    wait_state: store.InstanceWaitState = field(default_factory=store.InstanceWaitState)
    #: `user_scheduler_state.paused_at IS NOT NULL`; sin fila, `False`. Misma foto.
    paused_by_you: bool = False
    #: Vid de los items propios con pista, también `active`/`fulfilled` (X10).
    video_ids_by_track: Mapping[tuple[uuid.UUID, str | None], str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OwnDownloadList:
    """La vista por defecto de `GET /me/downloads`: jobs vivos y su versión."""

    version: int
    jobs: list[store.OwnDownloadSnapshot]


@dataclass(frozen=True, slots=True)
class VersionedOwnDownload:
    """Un job propio y la versión leída en la misma foto (respuestas de acción)."""

    version: int
    snapshot: store.OwnDownloadSnapshot | None


@dataclass(frozen=True, slots=True)
class OwnTrackAcquisitionStates:
    """Lo que `routes/catalog.py` necesita de adquisición, por pista, para
    proyectar un `TrackList` entero (ADR-0011 §10.2, pasos 3 y 4) en **una
    sola consulta de cada clase por petición**, no una por fila.

    Los dos campos son deliberadamente ralos (solo traen entrada para las
    pistas con algo que contar): la ausencia de `track_id` en
    `active_job_states` significa "sin job activo propio" -- que incluye
    tanto "no hay ningún job" como "hay uno, pero de otro usuario" (D-83,
    docstring de `store.find_own_active_jobs`) -- y la ausencia en
    `previously_failed_track_ids` significa "sin `failed` previo sin
    retirar". `RowAvailabilityInputs` ya trata ambas ausencias como su valor
    "ninguna" (`None` / `False`), así que no hace falta normalizar aquí a una
    entrada explícita por pista.
    """

    active_job_states: Mapping[uuid.UUID, JobState]
    previously_failed_track_ids: frozenset[uuid.UUID]
    #: Bytes del mismo job propio que `active_job_states` (misma consulta).
    active_job_progress: Mapping[uuid.UUID, OwnJobProgress] = field(default_factory=dict)
    #: Pistas cuyo job propio está en un lote y rotar el lote lo mueve (S7b1).
    rotatable_track_ids: frozenset[uuid.UUID] = frozenset()

    def is_rotatable(self, track_id: uuid.UUID) -> bool:
        return track_id in self.rotatable_track_ids

    def active_job_state_for(self, track_id: uuid.UUID) -> JobState | None:
        return self.active_job_states.get(track_id)

    def progress_for(self, track_id: uuid.UUID) -> OwnJobProgress | None:
        return self.active_job_progress.get(track_id)

    def previous_attempt_failed_for(self, track_id: uuid.UUID) -> bool:
        return track_id in self.previously_failed_track_ids


async def read_own_track_acquisition_states_on(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    track_ids: Sequence[uuid.UUID],
    progress_cache: ProgressCache | None = None,
) -> OwnTrackAcquisitionStates:
    """Las dos lecturas de pasos 3 y 4 (ADR-0011 §10.2) para un lote de pistas
    sobre una conexión ya abierta, para quien necesita leerlas en la misma
    transacción que la versión (`versioned_read`, spec m19 §1.2).
    """
    active_jobs = await store.find_own_active_jobs(
        connection, user_id=user_id, track_ids=track_ids
    )
    previously_failed_track_ids = await store.find_own_previous_failures(
        connection, user_id=user_id, track_ids=track_ids
    )
    active_job_progress = await live_progress_of_own_jobs(connection, active_jobs, progress_cache)
    return OwnTrackAcquisitionStates(
        # `visible_state`: con la solicitud propia `paused`, «Paused by you» (D-233).
        active_job_states={track_id: job.visible_state for track_id, job in active_jobs.items()},
        rotatable_track_ids=frozenset(
            track_id for track_id, job in active_jobs.items() if job.is_rotatable
        ),
        previously_failed_track_ids=previously_failed_track_ids,
        active_job_progress=active_job_progress,
    )


#: Regla 3 de ADR-0005 §7: job "no reclamado". En cualquiera de estos estados
#: no hay trabajo en curso que un worker tenga que abortar ni temporales que
#: limpiar, así que quedarse sin solicitantes cierra el job de inmediato, sin
#: pasar por la señal cooperativa de `cancel_requested`. Vive aquí (decisión
#: de negocio de esta sola regla) y no en `models.py`: no es una propiedad
#: estructural de la máquina de estados como sí lo son `TERMINAL_STATES` o
#: `CLAIMABLE_STATES`, es la política de qué hacer con cada uno cuando nadie
#: lo quiere ya.
_UNCLAIMED_JOB_STATES = frozenset(
    {
        JobState.REQUESTED,
        JobState.RESOLVING,
        JobState.QUEUED,
        JobState.AWAITING_PICK,
        JobState.PAUSED,
    }
)


async def close_job_if_no_requesters(
    connection: AsyncConnection, locked_job: store.LockedJob
) -> None:
    """Reglas 2 y 3 de ADR-0005 §7, tras retirar a un solicitante.

    Quien llama tiene la fila del job bloqueada (`store.lock_job`) y acaba de
    marcar `cancelled` a un solicitante. La comparten `withdraw_request` y la
    cancelación de un lote (`bulk_service`): la regla de qué hacer con un job
    sin solicitantes es una sola.
    """
    job_id = locked_job.id
    if await store.has_live_requesters(connection, job_id=job_id):
        # Regla 2: queda alguien más. El job sigue para ellos.
        return

    # Regla 3: no queda nadie. Tres ramas sobre el estado que vimos al
    # bloquear la fila -- no puede haber cambiado bajo nuestros pies, porque
    # lo tenemos bloqueado desde entonces.
    if locked_job.state in _UNCLAIMED_JOB_STATES:
        await store.cancel_unclaimed_job(connection, job_id=job_id)
        await store.record_job_event(
            connection,
            job_id=job_id,
            kind="withdrawn_unclaimed",
            from_state=locked_job.state,
            to_state=JobState.CANCELLED,
        )
    elif locked_job.state is JobState.DOWNLOADING:
        await store.request_job_cancellation(connection, job_id=job_id)
        await store.record_job_event(
            connection,
            job_id=job_id,
            kind="withdrawn_cancel_requested",
            from_state=locked_job.state,
            to_state=locked_job.state,
        )
    # `validating` y los tres terminales: deliberadamente sin tocar.
    # `validating` lo cierra el worker al terminar (regla 3); un terminal ya
    # está cerrado y no hay nada que hacer.


class AcquisitionService:
    def __init__(self, *, engine: AsyncEngine, settings: AcquisitionSettings) -> None:
        self._engine = engine
        self._settings = settings

    async def ensure_playable(
        self,
        *,
        track_id: uuid.UUID,
        variant_key: str,
        user_id: uuid.UUID,
        origin: RequesterOrigin,
        on_failed: OnFailedPolicy = OnFailedPolicy.SKIP,
    ) -> EnsuredAvailability:
        """`EnsureAvailability`, etapas E1 (identidad)-E3 (ADR-0005 §3).

        Todo en una transacción, como exige el ADR para E1-E3: la resolución
        de identidad, la lectura de la pool, la cuota, la política de fallo y
        la convergencia tienen que ver el mismo estado y confirmar juntas, o
        ninguna.

        **`NOTIFY` (paso 8) no se emite.** No existe todavía ningún worker
        que haga `LISTEN`, ni una convención de nombre de canal registrada
        (el equivalente, para canales, de `docs/specifications/
        advisory-lock-keys.md` para claves advisory). Emitirlo ahora sería
        inventar una convención que la tarea del worker tendría que adivinar
        o descartar; se deja para quien implemente esa tarea, y se señala en
        el informe de M13 en vez de resolverse aquí en silencio.
        """
        try:
            async with self._engine.begin() as connection:
                # Primera sentencia de la transacción, antes de cualquier
                # lectura (ADR-0005 §5.7): el advisory lock por usuario tiene
                # que cubrir la decisión entera, no solo el tramo de cuota,
                # para que contar-comparar-insertar sea atómico de verdad
                # bajo `READ COMMITTED`.
                await store.lock_active_request_quota(connection, user_id=user_id)
                return await self.ensure_playable_on(
                    connection,
                    track_id=track_id,
                    variant_key=variant_key,
                    user_id=user_id,
                    origin=origin,
                    on_failed=on_failed,
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar la admisión de la descarga."
            ) from exc

    async def ensure_playable_on(
        self,
        connection: AsyncConnection,
        *,
        track_id: uuid.UUID,
        variant_key: str,
        user_id: uuid.UUID,
        origin: RequesterOrigin,
        on_failed: OnFailedPolicy = OnFailedPolicy.SKIP,
    ) -> EnsuredAvailability:
        """Núcleo de `ensure_playable` sobre una conexión ya abierta.

        **Precondición:** quien llama ya está dentro de una transacción en
        `connection` y ya tiene el advisory lock por usuario
        (`store.lock_active_request_quota`, clave 5) para `user_id`. Este
        método ni abre transacción ni toma el lock: existe para que el alta
        de un lote admita muchas pistas en una sola transacción sin abrir una
        segunda conexión que se bloquearía contra la clave 5 que ya tiene.

        Lanza las mismas excepciones de dominio que `ensure_playable`
        (`TrackNotFoundError`, `VariantKeyMismatchError`,
        `TrackIdentityNotConfirmedError`, la de cuota, `DatabaseUnavailableError`
        por estados imposibles) sin tragarlas. Los `SQLAlchemyError` se dejan
        pasar: traducirlos es cosa del envoltorio, que es quien posee la
        transacción y decide si abortarla.
        """
        # Comprobación de coherencia de argumentos, no una etapa del
        # pipeline (ni E1 ni ninguna otra): que el `track_id` exista y
        # que el `variant_key` que mandó la llamada sea el suyo. Antes
        # el docstring de arriba la llamaba "E1 (validación)", y esa
        # etiqueta es justo lo que tapaba que la E1 real -- la de
        # abajo -- no existiera.
        existing_variant_key = await store.track_variant_key(
            connection, track_id
        )
        if existing_variant_key is None:
            raise TrackNotFoundError(f"No existe la pista {track_id}.")
        if existing_variant_key != variant_key:
            raise VariantKeyMismatchError(
                f"La variante pedida ({variant_key!r}) no es la de la "
                f"pista ({existing_variant_key!r})."
            )

        # E1 (ADR-0005 §3): identidad confirmada y vigente, antes de
        # tocar la pool o la cuota. Primero "vigente" (seguir
        # `merged_into_id` hasta la superviviente), luego
        # "confirmada" sobre esa identidad -- en ese orden, porque
        # preguntar por la confirmación de una pista ya retirada
        # contestaría sobre la identidad equivocada.
        # M24d §4.6: con bloqueo (`FOR KEY SHARE`) y en la transaccion de la admision; sin el, un merge en curso
        # deja el job colgado de una pista que ya no existe para el catalogo.
        effective_track_id = await lock_live_track_id(connection, track_id)
        if effective_track_id == track_id:
            effective_variant_key = existing_variant_key
        else:
            effective_variant_key = await store.track_variant_key(
                connection, effective_track_id
            )
            if effective_variant_key is None:
                # No debería poder pasar: `merged_into_id` es clave
                # ajena a `track.id` sin `ON DELETE`, así que la
                # superviviente existe mientras haya una fila que la
                # señale. Mismo criterio que el resto del módulo para
                # "no debería poder pasar" (ver más abajo,
                # `concurrent_job is None`).
                raise DatabaseUnavailableError(
                    f"La pista superviviente {effective_track_id} "
                    f"(fusión de {track_id}) no existe."
                )

        confirmed_identity = await matching_store.confirmed_identity_of(
            connection, effective_track_id
        )
        if confirmed_identity is None:
            raise TrackIdentityNotConfirmedError(
                f"La pista {effective_track_id} no tiene todavía un "
                "mapeo confirmado a un video_id; no se admite la "
                "descarga."
            )

        # Paso 2 (E2): la pool primero, antes que la cuota (D-84).
        # Sobre la identidad **vigente**: si `track_id` venía
        # fusionado, es la pool de la superviviente la que decide si
        # ya hay audio disponible, no la de la pista retirada.
        availability = await load_track_availability(
            connection, [effective_track_id]
        )
        if availability[effective_track_id] is TrackAvailability.AVAILABLE:
            return EnsuredAvailability(
                outcome=EnsureOutcome.ALREADY_IN_POOL,
                track_id=effective_track_id,
                job_id=None,
                job_state=None,
                created=False,
            )

        live_job = await store.find_live_job(
            connection,
            track_id=effective_track_id,
            variant_key=effective_variant_key,
        )

        live_requester_state = (
            await store.find_live_requester_state(
                connection, job_id=live_job.id, user_id=user_id
            )
            if live_job is not None
            else None
        )

        if (
            live_requester_state is RequesterState.PAUSED
            and origin not in store.LOOSE_ORIGINS
        ):
            # D-239: «Pausar todo» sigue en pie ante una petición que no
            # es de esta pista en concreto (un «Descargar todo», una
            # importación). Se responde como el atajo idempotente de
            # abajo: sin escritura, sin cuota, sin política de fallo.
            return EnsuredAvailability(
                outcome=EnsureOutcome.ACCEPTED,
                track_id=effective_track_id,
                job_id=live_job.id,
                job_state=live_job.state,
                created=False,
            )

        if live_requester_state is RequesterState.ACTIVE:
            # Idempotencia: la misma petición, otra vez. Ni cuota ni
            # política de fallo ni escritura -- no hay nada nuevo que
            # admitir. Se queda tal cual la aprobó la revisión.
            #
            # H5: `paused` queda **fuera** de este atajo. La pausa
            # propia sí escribe `paused` (S7a). Un usuario pausado que
            # vuelve a pedir *esa pista* (origen suelto: pulsar
            # Descargar, o reproducir y confirmar) está reanudando
            # (D-239, como «Reintentar» en D-238): atraviesa la cuota y
            # llega a `attach_requester`, que lo reactiva
            # (`DO UPDATE SET state = 'active'`). Con origen no suelto
            # lo atiende el bloque de arriba y sigue pausado.
            #
            # Excepción: una petición suelta (`LOOSE_ORIGINS`) sí
            # escribe, aunque el usuario ya sea solicitante vivo. Si
            # ya lo era a través de un lote, la suelta fija
            # `loose_requested_at` y adelanta lo que estaba en el lote
            # (ADR-0028 §5.2, D-228). `attach_requester` es
            # idempotente (conserva la primera marca) y no es una
            # solicitud nueva: ni cuota ni política de fallo.
            if origin in store.LOOSE_ORIGINS:
                await store.attach_requester(
                    connection,
                    job_id=live_job.id,
                    user_id=user_id,
                    origin=origin,
                )
            return EnsuredAvailability(
                outcome=EnsureOutcome.ACCEPTED,
                track_id=effective_track_id,
                job_id=live_job.id,
                job_state=live_job.state,
                created=False,
            )

        # Paso 4, antes que el paso 5 de convergencia (ADR-0005 §3):
        # la política ante un `failed` previo de *este* usuario se
        # decide haya o no un job vivo de otro usuario para la misma
        # variante. Un job vivo ajeno no exime a este usuario de su
        # propia política de `on_failed` -- si lo hiciera, pedir con
        # `skip` reintentaría en silencio justo cuando otro ya había
        # reencolado la variante, que es el defecto que esta regla
        # corrige.
        previous_failure = await store.find_previous_failure(
            connection,
            track_id=effective_track_id,
            variant_key=effective_variant_key,
            user_id=user_id,
        )
        if (
            previous_failure is not None
            and on_failed is OnFailedPolicy.SKIP
        ):
            return EnsuredAvailability(
                outcome=EnsureOutcome.PREVIOUS_FAILURE_SKIPPED,
                track_id=effective_track_id,
                job_id=previous_failure.job_id,
                job_state=JobState.FAILED,
                created=False,
            )

        # A partir de aquí se admite una solicitud nueva de verdad:
        # cuota primero, como pide el paso 3, y antes de escribir nada.
        await self._enforce_quota(connection, user_id=user_id)

        if live_job is not None:
            # Convergencia (paso 5): el job ajeno ya vivo es el
            # destino, tanto si no había `failed` previo como si había
            # uno y la política es `retry` -- no hay nada que
            # crear, el job vivo ya representa el intento en curso.
            if previous_failure is not None:
                # El fallo propio queda cerrado igualmente (§5.2.1):
                # el usuario pidió reintentar y ya no es un fallo suyo.
                await store.close_own_failed_requests(
                    connection,
                    user_id=user_id,
                    track_id=effective_track_id,
                    variant_key=effective_variant_key,
                )
                await bulk_store.repoint_active_items_from_failed_jobs(
                    connection,
                    user_id=user_id,
                    track_id=effective_track_id,
                    variant_key=effective_variant_key,
                    target_job_id=live_job.id,
                )
            # `attach_requester` recalcula el rango efectivo del destino,
            # ya con los items reapuntados: no hace falta otra llamada.
            await store.attach_requester(
                connection,
                job_id=live_job.id,
                user_id=user_id,
                origin=origin,
            )
            return EnsuredAvailability(
                outcome=EnsureOutcome.ACCEPTED,
                track_id=effective_track_id,
                job_id=live_job.id,
                job_state=live_job.state,
                created=False,
            )

        if previous_failure is not None:
            # on_failed = RETRY: el `failed` viejo no se reencola; se
            # cierran todas las solicitudes propias sobre él y se crea
            # un job nuevo (ADR-0005, enmienda 2026-11-11, §5.2.1).
            # Solo se llega aquí sin job vivo (si lo hubiera, la rama
            # de arriba ya habría convergido en él).
            await store.close_own_failed_requests(
                connection,
                user_id=user_id,
                track_id=effective_track_id,
                variant_key=effective_variant_key,
            )

        created_id = await store.create_job_if_absent(
            connection,
            track_id=effective_track_id,
            variant_key=effective_variant_key,
        )
        if created_id is not None:
            job_id = created_id
            # El job nace en `queued`, no en `requested`
            # (m13-download.md §2.2): informar lo que la fila
            # recién insertada dice de verdad.
            job_state = JobState.QUEUED
            created = True
        else:
            # Perdimos la carrera: otra petición concurrente creó
            # el job entre nuestra lectura y el INSERT. Es la
            # convergencia bajo contención real de ADR-0005 §15
            # (I1): nos adjuntamos al que ganó, no reintentamos
            # la creación.
            concurrent_job = await store.find_live_job(
                connection,
                track_id=effective_track_id,
                variant_key=effective_variant_key,
            )
            if concurrent_job is None:
                # No debería poder pasar: el índice único parcial
                # garantiza que, si nuestro INSERT chocó, hay una
                # fila viva que chocó con él. Si no está, algo
                # ajeno a este pipeline la movió a un terminal en
                # el instante exacto entre el choque y esta
                # lectura -- una ventana real pero sin camino
                # conocido en M13 (no hay worker todavía). Un
                # error explícito es más honesto que inventar un
                # job.
                raise DatabaseUnavailableError(
                    "La convergencia perdió la carrera sin dejar "
                    "un job vivo al que adjuntarse; vuelve a "
                    "intentarlo."
                )
            job_id = concurrent_job.id
            job_state = concurrent_job.state
            created = False

        if previous_failure is not None:
            await bulk_store.repoint_active_items_from_failed_jobs(
                connection,
                user_id=user_id,
                track_id=effective_track_id,
                variant_key=effective_variant_key,
                target_job_id=job_id,
            )
        # `attach_requester` recalcula el rango efectivo (ver arriba).
        await store.attach_requester(
            connection, job_id=job_id, user_id=user_id, origin=origin
        )
        return EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=effective_track_id,
            job_id=job_id,
            job_state=job_state,
            created=created,
        )

    async def ensure_quota_available(self, *, user_id: uuid.UUID) -> None:
        """Lectura de la cuota de solicitudes activas (D-57), sin escribir nada.

        Es la misma comprobación (`_enforce_quota`) que `ensure_playable` hace
        antes de admitir; existe para que `POST .../search-result` pueda cortar
        antes de llamar al proveedor (ADR-0020 §6, paso 4). No toma el advisory
        lock: es una pista previa, y `ensure_playable` la repite bajo el lock.
        """
        try:
            async with self._engine.connect() as connection:
                await self._enforce_quota(connection, user_id=user_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la cuota de descargas.") from exc

    async def track_variant_key(self, track_id: uuid.UUID) -> str | None:
        """El `variant_key` propio de la pista, para llamar a `ensure_playable`."""
        try:
            async with self._engine.connect() as connection:
                return await store.track_variant_key(connection, track_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la pista.") from exc

    async def withdraw_request(
        self, *, job_id: uuid.UUID, user_id: uuid.UUID
    ) -> WithdrawOutcome:
        """Retira la solicitud propia de un job (D-35, ADR-0005 §7).

        Cubre solo las reglas 1-4 de §7: cancelar es cerrar la relación de
        *este* usuario y nunca la de los demás (regla 1); si queda alguien
        más, el job sigue (regla 2); si no queda nadie, las tres ramas según
        el estado del job -- `cancelled` inmediato si no estaba reclamado,
        `cancel_requested` cooperativo si estaba `downloading`, y **nada** si
        estaba `validating` (los bytes ya están, y el asset beneficia a toda
        la pool, D-03 -- este método no lo cierra; lo cierra el worker al
        terminar de validar) (regla 3); repetir la retirada no hace nada la
        segunda vez (regla 4). Fuera de alcance a propósito: la cancelación
        administrativa global (regla 5, `downloads.queue.manage`, M24c), la
        devolución de coste al reloj virtual (regla 6, M15) y los lotes
        (reglas 7-8, M14).

        **Enmascaramiento (D-83).** Un job inexistente y un job ajeno tienen
        que dar el mismo resultado observable -- si no, alguien sin relación
        con el job podría usar la diferencia para averiguar que existe.
        Por eso esto nunca lanza "no encontrado" ni distingue sus causas: toda
        combinación de "no existe" / "no es mío" / "ya lo había retirado"
        cae en `WithdrawOutcome.NOTHING_TO_WITHDRAW`, sin mirar cuál fue.

        Todo en una transacción, con la fila del job bloqueada desde la
        primera lectura (`store.lock_job`): marcar al solicitante, contar
        cuántos quedan y decidir la rama de la regla 3 tienen que ver el mismo
        estado y confirmar juntos, igual que exige `ensure_playable` para
        E1-E3 y por el mismo motivo (ADR-0005 §7.4).
        """
        try:
            async with self._engine.begin() as connection:
                # Clave 5 primero, como la cancelación de un lote (M14 §3.3):
                # las dos tocan los items del usuario y las filas de job, y
                # sin un orden común (usuario -> job -> items) podrían
                # bloquearse entre sí.
                await store.lock_active_request_quota(connection, user_id=user_id)
                locked_job = await store.lock_job(connection, job_id=job_id)
                if locked_job is None:
                    # D-83: un job inexistente se trata exactamente igual que
                    # uno ajeno -- ver más abajo, la misma rama de salida.
                    return WithdrawOutcome.NOTHING_TO_WITHDRAW

                withdrew = await store.mark_requester_cancelled(
                    connection, job_id=job_id, user_id=user_id
                )
                if not withdrew:
                    # Ni relación con este job, ni nada que no estuviera ya
                    # retirado (regla 4): nada que hacer, y da el mismo
                    # resultado que un job inexistente (D-83).
                    return WithdrawOutcome.NOTHING_TO_WITHDRAW

                # M14 §3.3: los items vivos del propio usuario sobre este job
                # se cierran en la misma transacción, para que la proyección
                # y los items no se contradigan. Solo si de verdad se retiró
                # su petición; filtra por usuario (D-83).
                await bulk_store.cancel_live_items_for_job(
                    connection, user_id=user_id, job_id=job_id
                )
                await close_job_if_no_requesters(connection, locked_job)
                return WithdrawOutcome.WITHDRAWN
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar la retirada de la solicitud."
            ) from exc

    async def read_own_download(
        self, *, job_id: uuid.UUID, user_id: uuid.UUID
    ) -> store.OwnDownloadSnapshot | None:
        """El estado actual de un job para la ruta HTTP (`GET`/`POST /me/downloads`).

        Lectura corta sin transacción, mismo patrón que
        `matching/service.py::read`: un `GET` no necesita la atomicidad que sí
        exige E1-E3. `user_id` es obligatorio: `store.read_own_download`
        comprueba pertenencia por construcción (ver su docstring), así que
        esta capa no puede olvidarlo ni confiar en que quien llama ya la
        estableció.
        """
        try:
            async with self._engine.connect() as connection:
                return await store.read_own_download(
                    connection, job_id=job_id, user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el estado de la descarga."
            ) from exc

    async def read_download_version(self, *, user_id: uuid.UUID) -> int:
        """Sólo la versión de «mis descargas», en una transacción nueva.

        Para las respuestas de acción que no devuelven estado de job (cancelar,
        `already_in_pool`, el 202 uniforme): leída tras el `COMMIT` de la
        acción, es >= la que dejó ella (ADR-0027 §4).
        """
        try:
            async with versioned_read(self._engine, user_id=user_id) as (_, version):
                return version
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la versión de las descargas.") from exc

    async def read_own_download_versioned(
        self, *, job_id: uuid.UUID, user_id: uuid.UUID
    ) -> VersionedOwnDownload:
        """`read_own_download` más la versión, en la misma foto `REPEATABLE READ`.

        Para las respuestas de `POST /me/downloads`: tras el `COMMIT` de la
        admisión, una transacción nueva (ADR-0027 §4).
        """
        try:
            async with versioned_read(self._engine, user_id=user_id) as (connection, version):
                snapshot = await store.read_own_download(
                    connection, job_id=job_id, user_id=user_id
                )
                return VersionedOwnDownload(version=version, snapshot=snapshot)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el estado de la descarga."
            ) from exc

    async def list_own_downloads(self, *, user_id: uuid.UUID) -> OwnDownloadList:
        """La colección de "mis descargas" (D-83: nunca las de otro usuario)."""
        try:
            async with versioned_read(self._engine, user_id=user_id) as (connection, version):
                jobs = await store.list_own_downloads(connection, user_id=user_id)
                return OwnDownloadList(version=version, jobs=jobs)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer las descargas."
            ) from exc

    async def read_own_download_sources(
        self, *, user_id: uuid.UUID, progress_cache: ProgressCache | None = None
    ) -> OwnDownloadSources:
        """La versión y las cuatro lecturas de la pantalla Downloads en una
        sola transacción `REPEATABLE READ, READ ONLY`, con la versión primero.
        """
        try:
            async with versioned_read(self._engine, user_id=user_id) as (connection, version):
                live_jobs = await store.list_own_downloads(connection, user_id=user_id)
                attempts = await read_attempts_of_cached_jobs(
                    connection, [job.job_id for job in live_jobs], progress_cache
                )
                open_picks = await matching_store.list_own_open_picks(
                    connection, user_id=user_id
                )
                failed_jobs = await store.list_own_failed_jobs(connection, user_id=user_id)
                return OwnDownloadSources(
                    version=version,
                    live_jobs=live_jobs,
                    attempts=attempts,
                    batch_items=await bulk_store.list_own_download_items(
                        connection, user_id=user_id
                    ),
                    open_picks=open_picks,
                    failed_jobs=failed_jobs,
                    paused_by_you=bool(await own_pause.read_is_paused(connection, user_id=user_id)),
                    wait_state=await store.read_instance_wait_state(
                        connection, user_id=user_id
                    ),
                    video_ids_by_track=await bulk_store.read_own_video_ids_by_track(
                        connection,
                        user_id=user_id,
                        keys=bulk_store.video_id_lookup_keys(
                            live_jobs, open_picks, [failed.snapshot for failed in failed_jobs]
                        ),
                    ),
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer las descargas.") from exc

    async def _enforce_quota(
        self, connection: AsyncConnection, *, user_id: uuid.UUID
    ) -> None:
        limit = self._settings.max_active_requests_per_user
        if limit is None:
            # D-57 vía ADR-0005 §5.7: sin ajuste, sin cuota. No se inventa un
            # límite por no tener uno configurado.
            return
        active = await store.count_active_requests(connection, user_id=user_id)
        if active >= limit:
            raise ActiveRequestQuotaExceededError(limit=limit, active=active)
