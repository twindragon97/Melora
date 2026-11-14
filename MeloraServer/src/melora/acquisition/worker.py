"""El bucle del worker: reclama un job, descarga, publica. ADR-0005 §9.

Encargo de M13 citado literalmente en el prompt de la tarea (ADR-0005 §9):
reclamación con `SELECT ... FOR UPDATE SKIP LOCKED` + lease condicional, con
la descarga **siempre después del commit**; heartbeat que renueva el lease
sin tocar el lock del planificador; reaper que recupera leases vencidos y
borra el temporal; reintentos con backoff exponencial + jitter (sin suelo para
`rate_limited`: lo frena el planificador, ADR-0028); progreso acotado a como mucho una escritura por segundo o un
5 %; cancelación cooperativa en los puntos de control; y job envenenado tras
`max_lease_recoveries` sin dejar nunca un error.

### Dónde vive el SQL de este módulo, y por qué no en `acquisition/store.py`

El encargo pide explícitamente no tocar `acquisition/store.py` (entregado y
verificado) y, si hiciera falta una función nueva del store, decirlo en el
informe en vez de improvisarla. Las operaciones de este módulo (reclamar,
renovar lease, leer/escribir progreso, decidir reintento/fallo/poison,
reclamar leases vencidos) no tienen hoy ninguna función equivalente en
`store.py` -- sólo existen las de admisión y retirada (ADR-0005 §3 y §7). Así
que el SQL de este encargo vive **aquí**, en el módulo nuevo que el encargo sí
autoriza a crear, en vez de en los cuatro ficheros marcados como
no-tocar. Es una decisión de este implementador, no una cita del ADR, y se
señala en el informe para que se revise: el patrón establecido por
`service.py`/`store.py` (store.py = SQL, service.py = orquestación, con
pruebas de orquestación que sustituyen cada función de store.py por un doble,
ver `test_acquisition_withdraw.py`) sugiere que, en una siguiente pasada, este
SQL debería moverse a `store.py` para mantener la misma separación. No se
mueve ahora sólo porque la instrucción de esta tarea lo prohíbe explícitamente.

**Revisión M2 (posterior a M13):** esa siguiente pasada ocurrió, pero sólo a
medias y a propósito. Las tres sentencias que devuelven un job a `queued`
(`retry_job_after_transient_failure`, `requeue_job_after_lease_expiry`, y
`store.retry_failed_job` que ya vivía en `store.py`, retirada en M24c-5) se movieron/consolidaron
en `store.py` porque habían divergido en silencio: sólo una de las tres
limpiaba el progreso (`bytes_done`/`bytes_total`/`progress_updated_at`) del
intento muerto, y un `GET /me/downloads` enseñaba un porcentaje que mentía
(D-37). El resto del SQL de este módulo (reclamación, lease, progreso,
`job_attempt`) se queda aquí -- moverlo era una refactorización más grande,
fuera del alcance de ese arreglo, y la nota de arriba sigue siendo la
decisión vigente para esa parte.

### Por qué la descarga nunca puede ocurrir dentro de la transacción de reclamación

`_claim_next_job` abre su propia transacción (`async with engine.begin()`),
llama a `melora_claim_jobs` (que elige, cobra, marca y abre el intento) dentro
de ella, y **termina la función ahí** -- el `async with` se cierra (y por
tanto confirma) antes de que la función devuelva. Quien llama
(`AcquisitionWorker.run_once`) sólo ve el resultado ya confirmado y entonces,
y sólo entonces, invoca `self._audio_source.acquire(...)`. No hay ninguna
rama de código en la que `acquire` se llame desde dentro de ese `async with`:
estructuralmente, la conexión de la reclamación ya se devolvió al pool antes
de que exista la oportunidad de pedirle nada a la red. Las pruebas unitarias
comprueban esto con un motor falso que registra el orden de las llamadas
("begin→select→update→commit" antes que "acquire"), no leyendo el código de
buena fe.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import shutil
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import store
from melora.acquisition.progress_notifier import PROGRESS_CHANNEL, ProgressNotifier
from melora.acquisition.models import (
    FAILURE_CATALOG_MESSAGES,
    FailureClass,
    JobPhase,
    JobState,
    RETRYABLE_FAILURES,
    SchedulerOutcome,
)
from melora.acquisition.publication import AudioValidationError, FfprobeRunner, publish_audio
from melora.acquisition.settings import WorkerBackoffSettings, WorkerSettings
from melora.matching import store as matching_store
from melora.providers.audio_source import (
    AcquiredAudio,
    AcquisitionProgress,
    AcquisitionRequest,
    AudioSource,
    AudioSourceError,
)

logger = logging.getLogger(__name__)

#: ADR-0004 §3 / `publication.py`: el temporal de un job vive aquí mientras se
#: descarga. Sólo el worker lo usa -- `publish_audio` recibe ya la ruta del
#: fichero descargado, nunca este directorio entero.
_DEFAULT_TMP_JOBS_ROOT = Path("/data/tmp/jobs")

#: v1 tiene una sola fuente de audio (D-02, D-16): no hay todavía ningún
#: `source_kind` que leer de `AudioSource.capabilities`, así que se fija aquí
#: igual que ya hacen las pruebas de `publication.py`. El día que haya una
#: segunda fuente, esto se convierte en un atributo del adaptador.
_SOURCE_KIND = "youtube_music"


def default_worker_id() -> str:
    """Un identificador de proceso razonablemente único para `locked_by` y
    `job_attempt.worker_id`.

    No es un secreto ni necesita serlo (ADR-0005 §11 sólo prohíbe cookies,
    tokens y URLs firmadas en los logs): es sólo para poder atribuir qué
    proceso tiene cada lease al leer la tabla a mano durante una incidencia.
    """
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


# --- Tipos de datos, sin SQL ni I/O -----------------------------------------


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    """Lo que devuelve una reclamación satisfactoria."""

    id: uuid.UUID
    track_id: uuid.UUID
    variant_key: str
    #: Intentos **ya consumidos** antes de este (0 la primera vez).
    attempts: int
    #: Ordinal del `job_attempt` que `melora_claim_jobs` ya insertó para esta
    #: reclamación; ata la lease, el informe y los cierres a este intento.
    attempt_no: int


@dataclass(frozen=True, slots=True)
class JobInput:
    """Lo que el worker necesita saber de la pista para poder descargarla.

    `video_id` sale de `track_recording` (identidad confirmada, M11);
    `expected_duration_ms` de `track.duration_ms_canonical`, para que
    `publish_audio` pueda validar la duración medida contra ella.
    """

    video_id: str
    expected_duration_ms: int


# --- Backoff (ADR-0005 §8), pura y sin reloj real ---------------------------


def compute_backoff(
    *,
    attempt_no: int,
    settings: WorkerBackoffSettings,
    random_unit: Callable[[], float] = random.random,
) -> timedelta:
    """`base * 2**(attempt_no - 1)`, topado, con jitter ±`jitter_fraction`
    (ADR-0005 §8). No hay suelo para `rate_limited`: lo que impide golpear a
    YouTube es el freno de instancia (ADR-0028 §4.3).

    `attempt_no` es el número de intento que se **va a hacer** (1 para el
    primer reintento, no 0): así `attempt_no=1` da `base_seconds` sin topar
    todavía, que es la lectura literal de "30 s × 2^(n-1)" del encargo.

    `random_unit` se inyecta para que las pruebas no dependan de
    `random.random()` de verdad: debe devolver un valor en `[0, 1)`, igual que
    la función que sustituye.
    """
    exponent = max(attempt_no - 1, 0)
    raw_seconds = settings.base_seconds * (2**exponent)
    capped_seconds = min(raw_seconds, settings.cap_seconds)

    # Jitter simétrico sobre el valor ya topado: un ±20 % de 1800 s sigue
    # siendo mucho menos que un segundo backoff sin jitter que coincidiera
    # con el de otro job que falló al mismo tiempo por el mismo corte de red.
    jitter_span = capped_seconds * settings.jitter_fraction
    jittered_seconds = capped_seconds + (random_unit() * 2 - 1) * jitter_span

    seconds = max(jittered_seconds, 0.0)
    return timedelta(seconds=seconds)


# --- Qué hacer con un fallo ya clasificado, pura y sin reloj real -----------


@dataclass(frozen=True, slots=True)
class RetryDisposition:
    """El fallo es reintentable y no se agotaron los intentos: vuelve a `queued`."""

    attempts: int
    next_attempt_delay: timedelta
    failure_class: FailureClass
    failure_reason: str


@dataclass(frozen=True, slots=True)
class TerminalFailureDisposition:
    """El fallo es terminal: a `failed`, sin más reintentos."""

    attempts: int
    failure_class: FailureClass
    failure_reason: str


FailureDisposition = RetryDisposition | TerminalFailureDisposition


def decide_failure_disposition(
    *,
    attempts_before: int,
    failure_class: FailureClass,
    failure_reason: str,
    settings: WorkerSettings,
    random_unit: Callable[[], float] = random.random,
) -> FailureDisposition:
    """ADR-0005 §8: reintentable y con cupo -> `RetryDisposition`; si no,
    terminal. `RETRYABLE_FAILURES` ya decide qué clases son candidatas
    (`models.py`); esta función sólo añade el cupo de intentos, que es lo que
    el ADR describe aparte ("un fallo reintentable ... attempts += 1").
    """
    attempts_after = attempts_before + 1
    if failure_class in RETRYABLE_FAILURES and attempts_after < settings.max_attempts:
        delay = compute_backoff(
            attempt_no=attempts_after,
            settings=settings.backoff,
            random_unit=random_unit,
        )
        return RetryDisposition(
            attempts=attempts_after,
            next_attempt_delay=delay,
            failure_class=failure_class,
            failure_reason=failure_reason,
        )
    return TerminalFailureDisposition(
        attempts=attempts_after,
        failure_class=failure_class,
        failure_reason=failure_reason,
    )


@dataclass(frozen=True, slots=True)
class LeaseRequeueDisposition:
    """El lease venció pero el job todavía no es un job envenenado: vuelve a
    `queued` con backoff normal, clase `transient` (ADR-0005 §8: "jobs con
    `lease_expires_at < now()` vuelven a `queued` ... clase `transient`")."""

    attempts: int
    lease_recoveries: int
    next_attempt_delay: timedelta


@dataclass(frozen=True, slots=True)
class PoisonDisposition:
    """Superó `max_lease_recoveries`: a `failed` con `failure_class = poison`."""

    lease_recoveries: int


LeaseExpiryDisposition = LeaseRequeueDisposition | PoisonDisposition


def decide_lease_expiry_disposition(
    *,
    attempts_before: int,
    lease_recoveries_before: int,
    settings: WorkerSettings,
    random_unit: Callable[[], float] = random.random,
) -> LeaseExpiryDisposition:
    """ADR-0005 §8: "si supera `max_lease_recoveries` ... pasa a `failed` con
    `failure_class = poison`". `lease_recoveries_before` es el valor que la
    fila tenía *antes* de esta recuperación; la comparación es sobre el valor
    ya incrementado, que es lo que "supera" describe.
    """
    lease_recoveries_after = lease_recoveries_before + 1
    if lease_recoveries_after > settings.max_lease_recoveries:
        return PoisonDisposition(lease_recoveries=lease_recoveries_after)
    delay = compute_backoff(
        attempt_no=attempts_before + 1,
        settings=settings.backoff,
        random_unit=random_unit,
    )
    return LeaseRequeueDisposition(
        attempts=attempts_before + 1,
        lease_recoveries=lease_recoveries_after,
        next_attempt_delay=delay,
    )


# --- Progreso acotado (ADR-0005 §11), pura y sin reloj real -----------------


class ProgressThrottle:
    """Decide si un punto de progreso se escribe, sin tocar la base.

    "Como máximo una vez por segundo y job, o cada 5 %, lo que ocurra antes"
    (ADR-0005 §11): el primer punto siempre se escribe (no hay "antes" con el
    que comparar), y a partir de ahí se escribe si pasó el intervalo mínimo
    *o* si el porcentaje avanzó lo bastante desde la última escritura.

    Separada de cualquier escritura real a propósito: así se prueba la regla
    de cuándo escribir sin necesitar ninguna base de datos ni reloj real.
    """

    def __init__(
        self,
        *,
        min_interval_seconds: float,
        min_percent_step: float,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_interval_seconds = min_interval_seconds
        self._min_percent_step = min_percent_step
        self._monotonic = monotonic
        self._last_written_at: float | None = None
        self._last_written_percent: float | None = None
        self._last_dropped: AcquisitionProgress | None = None

    @property
    def last_dropped(self) -> AcquisitionProgress | None:
        """Último punto descartado desde la última escritura, si lo hay.

        Sin esto, un punto descartado por el límite (p. ej. el 99 %) no se
        escribiría nunca si la descarga termina justo después.
        """
        return self._last_dropped

    @staticmethod
    def _percent_of(progress: AcquisitionProgress) -> float | None:
        if progress.downloaded_bytes is None or not progress.total_bytes:
            # D-37: sin `total_bytes` no hay porcentaje honesto que calcular,
            # ni siquiera para decidir si escribir -- se cae al criterio de
            # tiempo, que no necesita este dato.
            return None
        return 100.0 * progress.downloaded_bytes / progress.total_bytes

    def should_write(self, progress: AcquisitionProgress) -> bool:
        write = self._decide(progress)
        self._last_dropped = None if write else progress
        return write

    def _decide(self, progress: AcquisitionProgress) -> bool:
        if self._last_written_at is None:
            return True
        now = self._monotonic()
        if now - self._last_written_at >= self._min_interval_seconds:
            return True
        percent = self._percent_of(progress)
        if percent is None:
            return False
        if self._last_written_percent is None:
            return True
        return abs(percent - self._last_written_percent) >= self._min_percent_step

    def record_write(self, progress: AcquisitionProgress) -> None:
        self._last_written_at = self._monotonic()
        percent = self._percent_of(progress)
        if percent is not None:
            self._last_written_percent = percent


class LatestProgressWriter:
    """Escribe el progreso de un job de uno en uno, y el último valor gana.

    Antes cada punto lanzaba su propio `create_task`: dos escrituras en vuelo
    podían confirmarse en orden inverso y la barra retrocedía. Aquí hay como
    mucho **una** escritura en vuelo; los puntos que llegan mientras tanto
    sobrescriben una única ranura pendiente, de modo que tras cada escritura
    sólo se escribe lo más reciente. Se eligió esto y no un `WHERE bytes_done
    <= :nuevo` porque la guarda en SQL descartaría un valor legítimamente menor
    (p. ej. un reintento interno del proveedor) y dejaría la fila congelada.

    `submit` es síncrono y no espera a la base: la descarga nunca se bloquea.
    """

    def __init__(self, write: Callable[[AcquisitionProgress], Awaitable[None]]) -> None:
        self._write = write
        self._pending: AcquisitionProgress | None = None
        self._runner: asyncio.Task[None] | None = None

    def submit(self, progress: AcquisitionProgress) -> None:
        self._pending = progress
        if self._runner is None or self._runner.done():
            self._runner = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while self._pending is not None:
            progress, self._pending = self._pending, None
            try:
                await self._write(progress)
            except Exception:
                # El progreso es accesorio: ningún fallo de escritura puede
                # matar el drenaje ni, vía `close()`, sustituir el resultado
                # real del job. `CancelledError` no es `Exception` y sigue
                # propagándose.
                logger.exception("Falló una escritura de progreso; se sigue")

    async def close(self) -> None:
        """Espera a que termine lo que haya en vuelo (el job va a cerrar).

        No relanza errores de escritura: `_drain` ya los absorbe.
        """
        if self._runner is not None:
            await self._runner


# --- SQL de este módulo (ver el docstring de arriba sobre por qué aquí) ----

#: ADR-0028 §2.3: la función elige, cobra, marca `downloading` e inserta el
#: `job_attempt` en la misma transacción. Devuelve una fila por job reclamado
#: (como mucho `:max_jobs`; con ritmo, una por llamada) o la **centinela**
#: (`job_id` NULL) con la espera sugerida.
_CLAIM_JOBS_SQL = text(
    "SELECT job_id, track_id, variant_key, attempts, attempt_no, retry_after_ms "
    "FROM melora_claim_jobs(:worker_id, :max_jobs, :lease_ttl)"
)

_LOCK_NOT_AVAILABLE_SQLSTATE = "55P03"
_DEADLOCK_DETECTED_SQLSTATE = "40P01"
#: `RAISE ... USING ERRCODE = 'MLR09'`: falta la fila del estado del planificador.
_SCHEDULER_STATE_MISSING_SQLSTATE = "MLR09"
#: `RAISE ... USING ERRCODE = 'MLR02'` de `melora_scheduler_report`: el intento ya
#: no es de este worker (lease perdida, reaper, informe repetido). Es el fencing
#: de siempre (H-4 de M13): no se cierra nada y no es un error.
_ATTEMPT_LOST_SQLSTATE = "MLR02"

_SCHEDULER_REPORT_SQL = text(
    "SELECT melora_scheduler_report(:worker_id, :job_id, :attempt_no, :outcome)"
)

#: Eventos de salud que `melora_scheduler_report` puede devolver (spec m15 §1.2).
#: No hay `CHECK` que los respalde -- es un valor de retorno --, así que el
#: worker valida contra esta lista antes de escribir nada en el log (D2-S.2).
_SCHEDULER_HEALTH_EVENTS = (
    "brake_started",
    "bot_check",
    "unavailable_streak_brake",
    "unavailable_streak_single_requester",
)

class AttemptLostError(Exception):
    """`melora_scheduler_report` dijo `MLR02`: este intento ya no es nuestro."""


async def _report_to_scheduler(
    connection: AsyncConnection,
    *,
    worker_id: str,
    job_id: uuid.UUID,
    attempt_no: int,
    outcome: SchedulerOutcome,
) -> object:
    """Informa del resultado. Debe ser la **primera** sentencia de la
    transacción de cierre: toma `acquisition_scheduler FOR UPDATE` y lo retiene
    hasta el `COMMIT` (D2-S.5), así que entre esta llamada y el `COMMIT` sólo
    puede haber SQL.

    Devuelve el evento de salud de la función, sin registrarlo: la transacción
    de cierre se repite (F7) y el aviso debe salir una vez por intento, con
    `_log_scheduler_health` tras `_run_closing_transaction`.

    Lanza `AttemptLostError` con `MLR02`; cualquier otro error se propaga.
    """
    try:
        return await connection.scalar(
            _SCHEDULER_REPORT_SQL,
            {
                "worker_id": worker_id,
                "job_id": job_id,
                "attempt_no": attempt_no,
                "outcome": outcome.value,
            },
        )
    except DBAPIError as exc:
        if _sqlstate(exc) == _ATTEMPT_LOST_SQLSTATE:
            raise AttemptLostError from exc
        raise


#: Errores transitorios de la transacción de cierre: `55P03` (el `lock_timeout`
#: de 5 s de la función sobre la fila del planificador), `40P01` (deadlock) y
#: `57014` (`statement_timeout`). Si la transacción abortó no hay nada
#: confirmado, y ADR-0028 §2.4 permite repetir un informe no confirmado.
_QUERY_CANCELED_SQLSTATE = "57014"
_CLOSE_RETRYABLE_SQLSTATES = (
    _LOCK_NOT_AVAILABLE_SQLSTATE,
    _DEADLOCK_DETECTED_SQLSTATE,
    _QUERY_CANCELED_SQLSTATE,
)
_CLOSE_MAX_ATTEMPTS = 3
#: Espera antes del reintento n: `base * n` (creciente). El latido sigue vivo
#: durante estas esperas (se cancela después del cierre), así que la lease aguanta.
_CLOSE_RETRY_BASE_DELAY_SECONDS = 0.5


async def _run_closing_transaction(
    engine: AsyncEngine,
    close: Callable[[AsyncConnection], Awaitable[bool]],
) -> bool:
    """Ejecuta `close` en una transacción nueva por intento y la repite, hasta
    `_CLOSE_MAX_ATTEMPTS` veces, ante un SQLSTATE transitorio. Si no se repitiera,
    el resultado del intento se perdería (la lease vence y el reaper reencola).

    `AttemptLostError` (`MLR02`) y cualquier otro error salen sin reintentar; al
    agotar los intentos se propaga el último error.
    """
    for attempt in range(1, _CLOSE_MAX_ATTEMPTS + 1):
        try:
            async with engine.begin() as connection:
                return await close(connection)
        except DBAPIError as exc:
            sqlstate = _sqlstate(exc)
            if sqlstate not in _CLOSE_RETRYABLE_SQLSTATES or attempt == _CLOSE_MAX_ATTEMPTS:
                raise
            logger.warning(
                "La transacción de cierre falló con sqlstate=%s; se repite (%d/%d)",
                sqlstate,
                attempt,
                _CLOSE_MAX_ATTEMPTS,
            )
            await asyncio.sleep(_CLOSE_RETRY_BASE_DELAY_SECONDS * attempt)
    raise AssertionError("inalcanzable")  # pragma: no cover


def _log_scheduler_health(event: object) -> None:
    """D2-S.2: línea sin `job_id`, sin racha y sin datos de usuario. Un nombre
    fuera de la lista se registra como desconocido **sin eco del valor**.
    """
    if event is None:
        return
    if event in _SCHEDULER_HEALTH_EVENTS:
        logger.warning("scheduler_health event=%s", event)
    else:
        logger.warning("scheduler_health_unknown")


@dataclass(frozen=True, slots=True)
class NothingToClaim:
    """No hay nada que reclamar ahora. `retry_after_seconds` es la espera que
    sugiere la función; `None` significa «sondeo normal» (pausa del admin,
    contención de locks o error de la función).
    """

    retry_after_seconds: float | None


def _sqlstate(exc: DBAPIError) -> str:
    return str(getattr(exc.orig, "sqlstate", "") or "").upper()


async def _claim_next_job(
    engine: AsyncEngine,
    *,
    worker_id: str,
    lease_ttl: timedelta,
) -> ClaimedJob | NothingToClaim:
    """Reclama un solo job (`run_once`)."""
    result = await _claim_jobs(engine, worker_id=worker_id, lease_ttl=lease_ttl, max_jobs=1)
    if isinstance(result, NothingToClaim):
        return result
    return result[0]


async def _claim_jobs(
    engine: AsyncEngine,
    *,
    worker_id: str,
    lease_ttl: timedelta,
    max_jobs: int,
) -> list[ClaimedJob] | NothingToClaim:
    """Reclama hasta `max_jobs` jobs elegibles con `melora_claim_jobs`.

    Toda la reclamación ocurre dentro de la función, en la única transacción
    de esta llamada, que se confirma al salir del `async with`. La función
    **no** descarga nada: quien llama recibe ya el resultado confirmado y
    decide, aparte, cuándo empezar a descargar (ver el docstring del módulo).
    La lista que vuelve nunca está vacía: sin jobs, es la centinela.

    `55P03` y `40P01` (ADR-0028 §2.5) son contención esperada, no un fallo:
    equivalen a «vacío, reintentar tras el sondeo» y no se registran. `MLR09`
    sí se registra (sólo el código, sin más datos). Cualquier otro error se
    propaga.
    """
    try:
        async with engine.begin() as connection:
            rows = (
                await connection.execute(
                    _CLAIM_JOBS_SQL,
                    {"worker_id": worker_id, "max_jobs": max_jobs, "lease_ttl": lease_ttl},
                )
            ).all()
    except DBAPIError as exc:
        sqlstate = _sqlstate(exc)
        if sqlstate in (_LOCK_NOT_AVAILABLE_SQLSTATE, _DEADLOCK_DETECTED_SQLSTATE):
            return NothingToClaim(retry_after_seconds=None)
        if sqlstate == _SCHEDULER_STATE_MISSING_SQLSTATE:
            logger.error(
                "melora_claim_jobs falló: falta el estado del planificador (sqlstate=%s)",
                sqlstate,
            )
            return NothingToClaim(retry_after_seconds=None)
        raise
    claimed = [
        ClaimedJob(
            id=row.job_id,
            track_id=row.track_id,
            variant_key=row.variant_key,
            attempts=row.attempts,
            attempt_no=row.attempt_no,
        )
        for row in rows
        if row.job_id is not None
    ]
    if claimed:
        return claimed
    retry_after_ms = rows[0].retry_after_ms if rows else None
    return NothingToClaim(
        retry_after_seconds=None if retry_after_ms is None else retry_after_ms / 1000
    )


async def _renew_lease(
    engine: AsyncEngine,
    *,
    job_id: uuid.UUID,
    attempt_no: int,
    worker_id: str,
    lease_ttl: timedelta,
) -> bool:
    """Renueva con `melora_renew_lease`, atada al intento. `False` = la lease
    ya no es de este intento (el reaper o otro worker se la llevó).
    """
    async with engine.begin() as connection:
        return bool(
            await connection.scalar(
                _RENEW_LEASE_SQL,
                {
                    "worker_id": worker_id,
                    "job_id": job_id,
                    "attempt_no": attempt_no,
                    "lease_ttl": lease_ttl,
                },
            )
        )


_RENEW_LEASE_SQL = text("SELECT melora_renew_lease(:worker_id, :job_id, :attempt_no, :lease_ttl)")


#: H-4, extensión (pregunta respondida en este encargo): ¿también aquí, que
#: no mueve `state`? Sí -- un worker zombi (H-5) escribiendo la fase de un
#: intento que ya no es suyo es observabilidad que miente igual que
#: `bytes_done` (retirado en S7b), aunque con menos
#: impacto porque la fase no sobrevive a ningún cálculo (D-37 es sobre
#: progreso, no sobre fase). Mismo fencing que las sentencias de transición
#: (`locked_by` + `state = 'downloading'`, mismo motivo: la fila sólo se
#: toca si el estado en que está todavía coincide con quien dice tenerla).
#:
#: A diferencia de esas sentencias, `_set_phase` (abajo) **no** mira el
#: `rowcount`: perder esta escritura puntual no deja nada escrito que
#: mienta -- simplemente la fase no avanzó para un intento que ya no existe
#: como tal --, así que no hay nada que abortar. Abortar el intento entero
#: por una escritura de observabilidad perdida sería peor que el problema
#: que el fencing evita.
_SET_PHASE_SQL = text(
    "UPDATE acquisition_job SET phase = :phase "
    "WHERE id = :job_id AND locked_by = :worker_id AND state = 'downloading' "
    "  AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = acquisition_job.id "
    "    AND attempt_no = :attempt_no AND ended_at IS NULL)"
)


#: R2-M3 (ADR-0028 §7, spec m15-queue §1.3): el intento deja anotado qué se
#: descarga (el video id). Transacción propia y corta, nunca abierta durante la
#: descarga (`idle_in_transaction_session_timeout` de 10 s). Sin mirar el
#: `rowcount`, igual que `_set_phase`: si el intento ya no está abierto no hay
#: nada que anotar.
_SET_SOURCE_REF_SQL = text(
    "UPDATE job_attempt SET source_ref = :source_ref "
    "WHERE job_id = :job_id AND attempt_no = :attempt_no AND ended_at IS NULL"
)


async def _record_source_ref(
    engine: AsyncEngine, *, job_id: uuid.UUID, attempt_no: int, source_ref: str
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            _SET_SOURCE_REF_SQL,
            {"job_id": job_id, "attempt_no": attempt_no, "source_ref": source_ref},
        )


async def _set_phase(
    engine: AsyncEngine,
    *,
    job_id: uuid.UUID,
    attempt_no: int,
    phase: JobPhase,
    worker_id: str,
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            _SET_PHASE_SQL,
            {
                "job_id": job_id,
                "phase": phase.value,
                "worker_id": worker_id,
                "attempt_no": attempt_no,
            },
        )


_NOTIFY_PROGRESS_SQL = text("SELECT pg_notify(:channel, :payload)")


async def _send_progress_notification(engine: AsyncEngine, payload: str) -> None:
    """Publica el aviso en una conexión AUTOCOMMIT propia (spec M19 §1.3).

    AUTOCOMMIT para que el aviso salga en el acto y no quede retenido, ni
    retenga nada, en la transacción de otra escritura.
    """
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(
            _NOTIFY_PROGRESS_SQL, {"channel": PROGRESS_CHANNEL, "payload": payload}
        )


_READ_CANCEL_REQUESTED_SQL = text(
    "SELECT cancel_requested FROM acquisition_job WHERE id = :job_id"
)


async def _is_cancel_requested(engine: AsyncEngine, *, job_id: uuid.UUID) -> bool:
    async with engine.connect() as connection:
        return bool(
            await connection.scalar(_READ_CANCEL_REQUESTED_SQL, {"job_id": job_id})
        )


#: M24d S7c (§4.5): relectura **con la fila bloqueada** justo antes de publicar.
#: `_is_cancel_requested` lee sin bloqueo y antes de `publish_audio`, que tarda
#: (ffprobe, hash, rename): un merge que levante `cancel_requested` o cancele el
#: job en ese intervalo no se veía. `FOR KEY SHARE` es el modo más débil que
#: choca con el `FOR UPDATE` del merge (así que el merge espera a esta
#: transacción o nosotros vemos su bandera) y **no** bloquea los `UPDATE` de
#: lease/progreso del propio worker, que no tocan la clave.
_LOCK_JOB_FOR_PUBLICATION_SQL = text(
    "SELECT state, cancel_requested FROM acquisition_job WHERE id = :job_id "
    "FOR KEY SHARE"
)


async def _publication_is_cancelled(
    connection: AsyncConnection, *, job_id: uuid.UUID
) -> bool:
    """`True` si el job ya no debe publicar: `cancelled` o `cancel_requested`.

    `validating` **no** cuenta, a propósito (D-367): el merge lo deja terminar y
    el fichero se publica sobre la absorbida, para no tirar trabajo hecho.
    """
    row = (
        await connection.execute(_LOCK_JOB_FOR_PUBLICATION_SQL, {"job_id": job_id})
    ).one_or_none()
    if row is None:
        return True
    return bool(row.cancel_requested) or row.state == JobState.CANCELLED.value


#: H-4 (auditoría de seguridad M13): fencing de lease. Estas tres sentencias
#: las ejecuta un worker que **cree** seguir siendo dueño del job (su propia
#: corrutina de `_run_attempt` sigue viva), pero puede llevar ya un lease
#: vencido -- H-5 es justo lo que hace probable ese escenario: el reaper ya
#: pudo haber reencolado el job (y borrado su temporal) mientras este mismo
#: worker seguía bloqueado terminando una descarga sana. Sin `locked_by =
#: :worker_id AND state = 'downloading'`, un worker así ("zombi") publicaría
#: `available`/`failed`/`cancelled` sobre un intento que ya no es el suyo --
#: pisando el reencolado del reaper o, peor, una descarga que otro worker ya
#: tiene en marcha. Mismo *fencing* que la reclamación condicional de
#: `_CLAIM_JOB_SQL` ya aplica, por la misma razón: la fila solo se mueve si
#: el estado en que la deja coincide con quien dice tenerla.
#:
#: El reaper (`_reap_one_expired_lease`, más abajo) **no** usa estas
#: sentencias fenced: él es justamente quien quita el job a un worker zombi,
#: así que exigirle `locked_by` propio no tendría sentido -- ver
#: `_MARK_FAILED_BY_REAPER_SQL`, su propia sentencia sin fencing.
_MARK_AVAILABLE_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'available', phase = NULL, resulting_asset_id = :asset_id, "
    "  terminal_at = now() "
    "WHERE id = :job_id AND locked_by = :worker_id AND state = 'downloading' "
    "  AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = acquisition_job.id "
    "    AND attempt_no = :attempt_no AND ended_at IS NULL)"
)

_MARK_FAILED_BY_WORKER_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'failed', phase = NULL, attempts = :attempts, "
    "  failure_class = :failure_class, failure_reason = :failure_reason, "
    "  terminal_at = now() "
    "WHERE id = :job_id AND locked_by = :worker_id AND state = 'downloading' "
    "  AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = acquisition_job.id "
    "    AND attempt_no = :attempt_no AND ended_at IS NULL)"
)

_MARK_CANCELLED_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'cancelled', phase = NULL, "
    "  terminal_at = now() "
    "WHERE id = :job_id AND locked_by = :worker_id AND state = 'downloading' "
    "  AND EXISTS (SELECT 1 FROM job_attempt WHERE job_id = acquisition_job.id "
    "    AND attempt_no = :attempt_no AND ended_at IS NULL)"
)

#: Sin fencing, a propósito (ver la nota de arriba): la usa únicamente el
#: reaper, en `_reap_one_expired_lease`, para marcar `poison` un job cuyo
#: `locked_by` es exactamente el worker zombi que el reaper está recuperando
#: -- exigirle que coincida con "su propio" `worker_id` no tiene sentido
#: porque el reaper no es ese worker.
_MARK_FAILED_BY_REAPER_SQL = text(
    "UPDATE acquisition_job SET "
    "  state = 'failed', phase = NULL, attempts = :attempts, "
    "  failure_class = :failure_class, failure_reason = :failure_reason, "
    "  terminal_at = now() "
    "WHERE id = :job_id"
)

_FINISH_JOB_ATTEMPT_SQL = text(
    "UPDATE job_attempt SET "
    "  ended_at = now(), error_class = :error_class, "
    "  error_detail = :error_detail, bytes_done = :bytes_done "
    "WHERE job_id = :job_id AND attempt_no = :attempt_no AND ended_at IS NULL"
)

#: L1 (re-revisión de S7a3): el reaper recupera el job de un worker que no
#: llegó a cerrar su intento. Sin `ended_at`, `read_job_attempts` lo seguía
#: viendo abierto y, entre el claim siguiente y el insert del intento nuevo, la
#: proyección podía servir el aviso del intento muerto. `job_attempt.error_class`
#: está acotada a las clases de fallo (CHECK de la migración 0016) y no tiene un
#: valor «lease vencido»: se usa la misma clase con que el reaper trata el job
#: (`transient` al reencolar, `poison` al envenenar) y el motivo va en
#: `error_detail`.
_CLOSE_OPEN_ATTEMPTS_AT_REAP_SQL = text(
    "UPDATE job_attempt SET "
    "  ended_at = now(), error_class = :error_class, "
    "  error_detail = :error_detail "
    "WHERE job_id = :job_id AND ended_at IS NULL"
)

_LEASE_EXPIRED_ATTEMPT_DETAIL = "lease vencido; el worker no cerró el intento"

_SELECT_TRACK_DURATION_SQL = text(
    "SELECT duration_ms_canonical FROM track WHERE id = :track_id"
)


async def _load_job_input(
    connection: AsyncConnection, *, track_id: uuid.UUID
) -> JobInput | None:
    """`(video_id, expected_duration_ms)`, o `None` si falta cualquiera de los
    dos (ver `JobInputMissingError`, que es lo que lanza quien llama)."""
    identity = await matching_store.confirmed_identity_of(connection, track_id)
    if identity is None:
        return None
    video_id, _confidence = identity
    duration_ms = await connection.scalar(
        _SELECT_TRACK_DURATION_SQL, {"track_id": track_id}
    )
    if duration_ms is None:
        return None
    return JobInput(video_id=video_id, expected_duration_ms=duration_ms)


def attempt_tmp_dir(tmp_jobs_root: Path, job_id: uuid.UUID, attempt_no: int) -> Path:
    """`<tmp_jobs_root>/<job_id>/<attempt_no>` (R2-M4): el temporal es del
    intento, no del job, para que un intento perdido que aún escribe y el que
    reclama el job después nunca compartan directorio."""
    return tmp_jobs_root / str(job_id) / str(attempt_no)


def _purge_job_tmp_dir(tmp_jobs_root: Path, job_id: uuid.UUID, attempt_no: int) -> None:
    """Borra el temporal de **ese intento** (y el directorio del job si queda
    vacío), nunca el de otro intento del mismo job. Nunca lanza: un temporal
    que no se borró es disco desperdiciado, corregible luego; abortar el resto
    del flujo por un `rmtree` que falla sería peor.
    """
    attempt_dir = attempt_tmp_dir(tmp_jobs_root, job_id, attempt_no)
    try:
        shutil.rmtree(attempt_dir, ignore_errors=True)
        try:
            attempt_dir.parent.rmdir()
        except OSError:
            pass  # no vacío (otro intento vivo) o ya no existe: nada que hacer
    except OSError:
        logger.warning("No se pudo borrar el temporal del job %s", job_id, exc_info=True)


# --- El worker propiamente dicho --------------------------------------------


class AcquisitionWorker:
    """Reclama, descarga y publica jobs de adquisición, uno detrás de otro.

    Un `AcquisitionWorker` representa el trabajo de un solo proceso; la
    concurrencia entre **varios** procesos/`worker_id` la da `SKIP LOCKED`,
    no esta clase (ADR-0005 §9: "varios workers").
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        audio_source: AudioSource,
        settings: WorkerSettings,
        tmp_jobs_root: Path = _DEFAULT_TMP_JOBS_ROOT,
        worker_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        random_unit: Callable[[], float] = random.random,
        run_ffprobe: FfprobeRunner | None = None,
        media_root: Path | None = None,
    ) -> None:
        self._engine = engine
        self._audio_source = audio_source
        self._settings = settings
        self._tmp_jobs_root = tmp_jobs_root
        self._worker_id = worker_id or default_worker_id()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._random_unit = random_unit
        # Mismo motivo que `audio_source`/`clock`/`random_unit`: `ffprobe` no
        # está instalado en este host (solo en la imagen del worker), así que
        # sin este punto de inyección ninguna prueba podría ejercitar
        # `publish_audio` sin el binario real.
        self._run_ffprobe = run_ffprobe
        # Mismo motivo que `run_ffprobe`: sin esto, `publish_audio` siempre
        # caía a su valor por defecto (`/data/media/audio`), y ninguna prueba
        # podía aislar dónde aterrizan los ficheros publicados sin un
        # `monkeypatch` del nombre importado en este módulo. `None` conserva
        # el comportamiento de siempre -- se traduce a "no pasar `media_root`"
        # en la llamada, nunca a pasar `None` literal (`publish_audio` no lo
        # admite: su parámetro tiene un `Path` concreto por defecto, no una
        # rama de `None`).
        self._media_root = media_root
        # Intentos que ya no se pueden cancelar por lease perdida (F13): han
        # empezado a publicar o a cerrar. Se llena en `_mark_past_cancellation`
        # y se vacía en `_process_claimed_job`.
        self._uncancellable_attempts: set[tuple[uuid.UUID, int]] = set()

    def _mark_past_cancellation(self, job_id: uuid.UUID, attempt_no: int) -> None:
        """A partir de aquí perder la lease ya no cancela el intento.

        Publicar: cancelar durante `to_thread(...)` interrumpe la espera pero el
        hilo termina el `rename` y el `INSERT` no llega a ejecutarse (fichero en
        el layout final sin fila). Cerrar: `melora_renew_lease` también devuelve
        `False` si el propio intento ya tiene `ended_at`, y cancelar tras el
        `COMMIT` del cierre dejaría el temporal y un aviso falso. En ambos casos
        el cierre ya está protegido por `MLR02`.
        """
        self._uncancellable_attempts.add((job_id, attempt_no))

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def _attempt_dir(self, job_id: uuid.UUID, attempt_no: int) -> Path:
        return attempt_tmp_dir(self._tmp_jobs_root, job_id, attempt_no)

    async def run_once(self) -> bool:
        """Reclama como mucho un job y lo procesa hasta un estado terminal o
        hasta que vuelve a `queued`. Devuelve si había algo que reclamar.
        """
        return await self._claim_and_process() is None

    async def _claim_and_process(self) -> float | None:
        """Devuelve `None` si procesó un job, o los segundos a esperar antes
        de volver a reclamar (la espera sugerida por la centinela, acotada por
        el sondeo normal).

        Cualquier excepción **no clasificada** (de red a la base de datos, o
        un error de programación) se deja propagar tras registrarla: el job
        se queda `downloading` con su lease, y el reaper es quien lo recupera
        -- no se inventa aquí una clase de fallo para un error que
        `youtube_music_audio.py`/`publication.py` no clasificaron.
        """
        poll_seconds = self._settings.job_poll_interval_seconds
        claim = await _claim_next_job(
            self._engine,
            worker_id=self._worker_id,
            lease_ttl=timedelta(seconds=self._settings.lease_ttl_seconds),
        )
        if isinstance(claim, NothingToClaim):
            if claim.retry_after_seconds is None:
                return poll_seconds
            return min(max(claim.retry_after_seconds, 0.0), poll_seconds)

        try:
            await self._process_claimed_job(claim)
        except Exception:
            logger.exception(
                "El job %s falló sin clasificar; se deja al reaper (job_id=%s, "
                "attempt_no=%d)",
                claim.id,
                claim.id,
                claim.attempt_no,
            )
            raise
        return None

    async def _process_claimed_job(self, claimed: ClaimedJob) -> None:
        attempt_task = asyncio.create_task(
            self._run_attempt(claimed, attempt_no=claimed.attempt_no)
        )
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(claimed.id, claimed.attempt_no)
        )
        lease_lost = False

        def cancel_attempt_if_lease_lost(finished: asyncio.Task[None]) -> None:
            # R2-M4: `_heartbeat_loop` sólo termina sola cuando
            # `melora_renew_lease` dijo `False`. Sin cancelar el intento,
            # `acquire` seguiría hasta `acquire_timeout_seconds` pidiendo a
            # YouTube para un intento perdido. Cancelar `acquire` mata el
            # subproceso (ver su comentario) y no se cierra nada, como con MLR02.
            nonlocal lease_lost
            if finished.cancelled() or finished.exception() is not None:
                return
            if (claimed.id, claimed.attempt_no) in self._uncancellable_attempts:
                return
            lease_lost = True
            attempt_task.cancel()

        heartbeat_task.add_done_callback(cancel_attempt_if_lease_lost)
        try:
            await attempt_task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if not lease_lost or (current is not None and current.cancelling() > 0):
                raise
            logger.warning(
                "job_id=%s attempt_no=%d: lease perdida; intento cancelado sin "
                "cerrar nada",
                claimed.id,
                claimed.attempt_no,
            )
        except AttemptLostError:
            # `MLR02` del informe (I19): el intento ya no es de este worker, la
            # transacción de cierre se deshizo entera. No es un error y no se
            # reintenta el informe.
            logger.warning(
                "job_id=%s attempt_no=%d: el intento ya no es de este worker; "
                "no se cierra nada",
                claimed.id,
                claimed.attempt_no,
            )
        finally:
            # Única purga del temporal propio, pase lo que pase (éxito, fallo,
            # cancelación, lease perdida, MLR02, cierre con fencing, error no
            # clasificado, apagado). Es seguro porque el directorio es del
            # intento (`<job_id>/<attempt_no>`) y el intento termina aquí; y
            # llega tras esperar a `attempt_task`, así que el subproceso de
            # `acquire` ya está muerto (su cancelación lo mata).
            _purge_job_tmp_dir(self._tmp_jobs_root, claimed.id, claimed.attempt_no)
            self._uncancellable_attempts.discard((claimed.id, claimed.attempt_no))
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass

    async def _heartbeat_loop(self, job_id: uuid.UUID, attempt_no: int) -> None:
        """Renueva la lease cada `heartbeat_interval_seconds` hasta que se
        cancela (ADR-0005 §9: `lease_ttl / 4` en los valores de arranque).

        Una renovación que falla por la base de datos se registra y el bucle
        sigue: si el fallo persiste, la lease termina venciendo y el reaper
        recupera el job. Si `melora_renew_lease` devuelve `False`, la lease
        ya no es de este intento: no es un fallo de base de datos, y renovar
        de nuevo no cambiaría nada, así que el bucle termina.
        """
        lease_ttl = timedelta(seconds=self._settings.lease_ttl_seconds)
        while True:
            await asyncio.sleep(self._settings.heartbeat_interval_seconds)
            try:
                still_ours = await _renew_lease(
                    self._engine,
                    job_id=job_id,
                    attempt_no=attempt_no,
                    worker_id=self._worker_id,
                    lease_ttl=lease_ttl,
                )
            except SQLAlchemyError:
                logger.exception("No se pudo renovar el lease del job %s", job_id)
                continue
            if not still_ours:
                logger.warning(
                    "La lease del job %s (attempt_no=%d) ya no es de este worker; "
                    "se deja de renovar",
                    job_id,
                    attempt_no,
                )
                return

    async def _run_attempt(self, claimed: ClaimedJob, *, attempt_no: int) -> None:
        job_id = claimed.id

        if await _is_cancel_requested(self._engine, job_id=job_id):
            await self._finish_cancelled(claimed, attempt_no=attempt_no)
            return

        async with self._engine.connect() as connection:
            job_input = await _load_job_input(connection, track_id=claimed.track_id)
        if job_input is None:
            await self._finish_failure(
                claimed,
                attempt_no=attempt_no,
                failure_class=FailureClass.VALIDATION,
                failure_reason=(
                    "no se encontró identidad confirmada o duración canónica "
                    "para la pista al procesar el job"
                ),
            )
            return

        await _record_source_ref(
            self._engine,
            job_id=job_id,
            attempt_no=attempt_no,
            source_ref=job_input.video_id,
        )
        await _set_phase(
            self._engine,
            job_id=job_id,
            attempt_no=attempt_no,
            phase=JobPhase.FETCHING,
            worker_id=self._worker_id,
        )

        notifier = ProgressNotifier(
            job_id=job_id,
            attempt_no=attempt_no,
            send=lambda payload: _send_progress_notification(self._engine, payload),
        )
        await notifier.notify(bytes_done=0, bytes_total=None, phase=JobPhase.FETCHING)

        destination_dir = self._attempt_dir(job_id, attempt_no)
        throttle = ProgressThrottle(
            min_interval_seconds=self._settings.progress_min_interval_seconds,
            min_percent_step=self._settings.progress_min_percent_step,
        )

        async def write_current(progress: AcquisitionProgress) -> None:
            # D-224: el progreso por tick ya no se escribe en la fila; viaja
            # sólo por `pg_notify`. `notify` no lanza (registra con límite).
            await notifier.notify(
                bytes_done=progress.downloaded_bytes or 0,
                bytes_total=progress.total_bytes,
            )

        progress_writer = LatestProgressWriter(write_current)

        def on_progress(progress: AcquisitionProgress) -> None:
            if not throttle.should_write(progress):
                return
            throttle.record_write(progress)
            # `on_progress` es síncrono (puerto `AudioSource`), pero ya
            # corremos sobre el bucle de eventos de `acquire`: `submit` no
            # espera a la base, así que la lectura del subproceso no se
            # bloquea, y el escritor garantiza que no se envíe un valor
            # viejo después de uno nuevo.
            progress_writer.submit(progress)

        async def acquire_then_settle_progress() -> AcquiredAudio:
            # El escritor se cierra aquí, justo al volver o fallar `acquire`,
            # y por tanto ANTES de cualquier `_finish_*`: ninguna escritura de
            # progreso puede cruzarse con el estado terminal. (El `UPDATE` de
            # progreso además está vallado por `locked_by` y `state`, pero eso
            # es defensa en profundidad, no el orden que se busca.)
            try:
                acquired = await asyncio.wait_for(
                    self._audio_source.acquire(
                        AcquisitionRequest(
                            video_id=job_input.video_id,
                            destination_dir=destination_dir,
                        ),
                        on_progress,
                    ),
                    timeout=self._settings.acquire_timeout_seconds,
                )
                if throttle.last_dropped is not None:
                    progress_writer.submit(throttle.last_dropped)
                return acquired
            finally:
                await progress_writer.close()

        try:
            # Plazo global por intento (hallazgo de revisión de código,
            # m13-download.md §4.6): `--socket-timeout 30` de
            # `youtube_music_audio.py` es por socket, no global, así que un
            # yt-dlp colgado -- no un error, un proceso que simplemente no
            # avanza -- mantenía el job vivo indefinidamente: el *heartbeat*
            # renueva el lease mientras el proceso del worker viva, sin mirar
            # si la descarga avanza. Y el job colgado ocupa una de las
            # ranuras del worker todo ese tiempo. `asyncio.wait_for` cancela `acquire()` al vencer el
            # plazo; `youtube_music_audio.py` es quien mata el subproceso al
            # recibir esa cancelación (ver su comentario), así que aquí no
            # queda ningún hijo huérfano que cerrar.
            acquired = await acquire_then_settle_progress()
        except AudioSourceError as exc:
            await self._finish_failure(
                claimed,
                attempt_no=attempt_no,
                failure_class=exc.failure_class,
                failure_reason=str(exc),
                scheduler_outcome=exc.scheduler_outcome,
            )
            return
        except TimeoutError:
            # `TRANSIENT`, no una clase nueva: un cuelgue puede ser pasajero,
            # y si se repite, los reintentos se agotan y el job acaba
            # terminal por el camino normal -- igual que el 403 anti-bot
            # (m13-download.md §4.5.1). El mensaje persistido sale del
            # catálogo como cualquier otro fallo (`_finish_failure`); éste es
            # sólo el detalle crudo para el log de depuración.
            await self._finish_failure(
                claimed,
                attempt_no=attempt_no,
                failure_class=FailureClass.TRANSIENT,
                failure_reason=(
                    "la adquisición superó el plazo global del intento "
                    f"({self._settings.acquire_timeout_seconds:.0f} s) sin "
                    "terminar; posible cuelgue del proveedor de audio"
                ),
            )
            return
        finally:
            # Red de seguridad: `close()` ya se llamó dentro de
            # `acquire_then_settle_progress` (es idempotente); esto cubre
            # cualquier otra salida del `try`.
            await progress_writer.close()

        if await _is_cancel_requested(self._engine, job_id=job_id):
            await self._finish_cancelled(claimed, attempt_no=attempt_no, downloaded=acquired)
            return

        try:
            await self._finish_success(
                claimed,
                attempt_no=attempt_no,
                job_input=job_input,
                acquired=acquired,
                progress_notifier=notifier,
            )
        except AudioValidationError as exc:
            # `publish_audio` midió y el fichero no pasó validación (forma de
            # los streams o duración, ver su docstring): los bytes ya
            # descargados se descartan con el resto del temporal -- a
            # diferencia de una publicación satisfactoria, aquí nunca hubo
            # `rename`, así que no queda nada a medio publicar.
            await self._finish_failure(
                claimed,
                attempt_no=attempt_no,
                failure_class=exc.failure_class,
                failure_reason=str(exc),
            )

    async def _finish_success(
        self,
        claimed: ClaimedJob,
        *,
        attempt_no: int,
        job_input: JobInput,
        acquired: AcquiredAudio,
        progress_notifier: ProgressNotifier | None = None,
    ) -> None:
        job_id = claimed.id
        self._mark_past_cancellation(job_id, attempt_no)
        await _set_phase(
            self._engine,
            job_id=job_id,
            attempt_no=attempt_no,
            phase=JobPhase.INGESTING,
            worker_id=self._worker_id,
        )
        if progress_notifier is not None:
            await progress_notifier.notify(phase=JobPhase.INGESTING)
        # `publish_audio` mide, valida, hashea y renombra **antes** de escribir
        # ninguna fila (ver su docstring), así que va en su propia transacción,
        # *antes* de la de cierre: el informe de la de cierre toma la fila del
        # planificador hasta el `COMMIT` (D2-S.5) y no puede esperar a ffprobe,
        # al hash ni al `rename`. Si el cierre pierde el intento, el asset ya
        # publicado se queda en la pool compartida (D-03), como siempre.
        #
        # `media_root` sólo se pasa si hay uno inyectado: `publish_audio`
        # no tiene una rama de `None` para este parámetro (a diferencia
        # de `run_ffprobe`), así que pasar `None` literal rompería
        # `_destination_path`. Omitir la clave deja que `publish_audio`
        # use su propio valor por defecto, igual que siempre.
        publish_audio_kwargs: dict[str, Path] = (
            {"media_root": self._media_root} if self._media_root is not None else {}
        )
        async with self._engine.begin() as connection:
            # M24d S7c: con la fila del job bloqueada, antes de tocar nada.
            if await _publication_is_cancelled(connection, job_id=job_id):
                published = None
            else:
                published = await publish_audio(
                    connection,
                    track_id=claimed.track_id,
                    downloaded_file=acquired.file_path,
                    expected_duration_ms=job_input.expected_duration_ms,
                    source_kind=_SOURCE_KIND,
                    source_ref=job_input.video_id,
                    acquired_by_source_id=None,
                    clock=self._clock,
                    run_ffprobe=self._run_ffprobe,
                    **publish_audio_kwargs,
                )
        if published is None:
            await self._finish_cancelled(claimed, attempt_no=attempt_no, downloaded=acquired)
            return
        scheduler_event: object = None

        async def close(connection: AsyncConnection) -> bool:
            nonlocal scheduler_event
            scheduler_event = await _report_to_scheduler(
                connection,
                worker_id=self._worker_id,
                job_id=job_id,
                attempt_no=attempt_no,
                outcome=SchedulerOutcome.CLEAN,
            )
            result = await connection.execute(
                _MARK_AVAILABLE_SQL,
                {
                    "job_id": job_id,
                    "asset_id": published.asset_id,
                    "worker_id": self._worker_id,
                    "attempt_no": attempt_no,
                },
            )
            if result.rowcount == 0:
                # H-4: fencing. El `UPDATE` de arriba no tocó ninguna fila --
                # ya no somos dueños de este intento (el lease venció y el
                # reaper, u otro worker, ya movió el job). No escribimos
                # `job_attempt` ni `job_event` de un intento que ya no es
                # nuestro: hacerlo pisaría el historial del intento que sí lo
                # es ahora.
                #
                # Qué pasa con lo que `publish_audio` ya hizo (decisión de
                # este arreglo, no una cita del ADR): el `rename` al layout
                # final y el `INSERT` de `audio_asset`/`track_asset` ya se
                # confirmaron en su propia transacción, anterior a la de
                # cierre -- no se deshacen. D-03 dice que la
                # pool de audio es compartida entre usuarios; unos bytes ya
                # hasheados, validados y en su ruta final son contenido
                # correcto para *cualquier* job que pida esta misma pista
                # después, independientemente de qué intento concreto ganó la
                # carrera de fencing. Tirar ese trabajo bueno solo porque este
                # intento en concreto llegó tarde sería peor que dejarlo.
                #
                # El temporal del intento se purga igualmente en el `finally`
                # de `_process_claimed_job`: es `<job_id>/<attempt_no>`, así
                # que no toca el de otro intento.
                logger.warning(
                    "job_id=%s track_id=%s attempt_no=%d: perdimos el lease "
                    "antes de publicar 'available'; el asset %s ya quedó en "
                    "la pool compartida (D-03) pero el job ya no es nuestro",
                    job_id,
                    claimed.track_id,
                    attempt_no,
                    published.asset_id,
                )
                return False
            if progress_notifier is not None:
                # Bytes finales dentro de la transacción que cierra la
                # descarga: `pg_notify` entrega al confirmar, así que quien
                # escucha ve el tamaño final a la vez que el estado
                # `available`, nunca antes. El payload lo construimos
                # nosotros y está acotado, así que su contenido no falla. Lo
                # que sí puede fallar es el COMMIT con la cola de NOTIFY de
                # PostgreSQL llena, y entonces deshace esta transacción: es el
                # mismo modo de fallo que el aviso de 0033; lo vigila el
                # sondeo de `pg_notification_queue_usage`.
                await connection.execute(
                    _NOTIFY_PROGRESS_SQL,
                    {
                        "channel": PROGRESS_CHANNEL,
                        "payload": progress_notifier.next_payload(
                            bytes_done=published.byte_size,
                            bytes_total=published.byte_size,
                        ),
                    },
                )
            await connection.execute(
                _FINISH_JOB_ATTEMPT_SQL,
                {
                    "job_id": job_id,
                    "attempt_no": attempt_no,
                    "error_class": None,
                    "error_detail": None,
                    # `published.byte_size`, no un `stat()` sobre
                    # `acquired.file_path`: `publish_audio` ya hizo
                    # `os.replace(acquired.file_path, destination)` unas
                    # líneas antes, así que el fichero ya no existe en esa
                    # ruta y `.exists()` siempre da `False` -- el historial
                    # de intentos quedaría con "0 bytes descargados" tras
                    # una descarga correcta. `publish_audio` midió el tamaño
                    # **antes** de mover el fichero (ver `PublishedAudioAsset
                    # .byte_size`), así que ese es el valor autoritativo, no
                    # una nueva medición. Ninguna prueba unitaria lo había
                    # visto porque dobla `publish_audio` entero -- el
                    # `rename` nunca ocurre y el fichero sigue en su sitio --
                    # y la de integración no llegaba porque la cadena se
                    # rompía antes (ver `store.py::_CREATE_JOB_SQL`).
                    "bytes_done": published.byte_size,
                },
            )
            await store.record_job_event(
                connection,
                job_id=job_id,
                kind="published",
                from_state=JobState.DOWNLOADING,
                to_state=JobState.AVAILABLE,
            )
            return True

        self._mark_past_cancellation(job_id, attempt_no)
        closed = await _run_closing_transaction(self._engine, close)
        _log_scheduler_health(scheduler_event)
        if not closed:
            return
        logger.info(
            "job_id=%s track_id=%s attempt_no=%d error_class=none: publicado "
            "(reused_existing_asset=%s)",
            job_id,
            claimed.track_id,
            attempt_no,
            published.reused_existing_asset,
        )

    async def _finish_failure(
        self,
        claimed: ClaimedJob,
        *,
        attempt_no: int,
        failure_class: FailureClass,
        failure_reason: str,
        scheduler_outcome: SchedulerOutcome = SchedulerOutcome.NEUTRAL,
    ) -> None:
        """`scheduler_outcome` es la señal al freno de instancia: la decide el
        clasificador del proveedor (ADR-0028 §4.1); todo fallo que no viene de
        él (validación, plazo, identidad) es `neutral`.

        `failure_reason`, tal como llega aquí, es el detalle **crudo** de
        quien detectó el fallo: puede ser la línea `ERROR:` de yt-dlp o el
        `stderr` de ffprobe (`AudioSourceError`/`AudioValidationError`), o un
        texto ya propio del worker (p. ej. "no se encontró identidad
        confirmada..."). Lo primero es contenido de un proceso externo y
        H-2 (auditoría de seguridad M13) prohíbe que llegue tal cual a una
        columna que una ruta HTTP proyecta (`routes/downloads.py`): puede
        nombrar rutas internas del servidor, este mismo `job_id` dentro de
        una ruta de fichero, o -- el día que D-29 traiga credenciales de
        instancia -- un fichero de cookies o un token. Por eso **solo** el
        mensaje de catálogo de `FAILURE_CATALOG_MESSAGES` se persiste; el
        texto crudo se registra en el log del worker (nivel `debug`, nunca
        expuesto por ninguna ruta) y nada más.
        """
        job_id = claimed.id
        logger.debug(
            "job_id=%s failure_class=%s detalle crudo (no persistido): %s",
            job_id,
            failure_class.value,
            failure_reason,
        )
        catalog_reason = FAILURE_CATALOG_MESSAGES[failure_class]
        disposition = decide_failure_disposition(
            attempts_before=claimed.attempts,
            failure_class=failure_class,
            failure_reason=catalog_reason,
            settings=self._settings,
            random_unit=self._random_unit,
        )
        is_retry = isinstance(disposition, RetryDisposition)
        event_kind = "attempt_failed_retry" if is_retry else "attempt_failed_terminal"
        to_state = JobState.QUEUED if is_retry else JobState.FAILED

        scheduler_event: object = None

        async def close(connection: AsyncConnection) -> bool:
            nonlocal scheduler_event
            scheduler_event = await _report_to_scheduler(
                connection,
                worker_id=self._worker_id,
                job_id=job_id,
                attempt_no=attempt_no,
                outcome=scheduler_outcome,
            )
            if isinstance(disposition, RetryDisposition):
                still_ours = await store.retry_job_after_transient_failure(
                    connection,
                    job_id=job_id,
                    worker_id=self._worker_id,
                    attempt_no=attempt_no,
                    attempts=disposition.attempts,
                    backoff_seconds=disposition.next_attempt_delay.total_seconds(),
                    failure_class=disposition.failure_class.value,
                    failure_reason=disposition.failure_reason,
                )
            else:
                result = await connection.execute(
                    _MARK_FAILED_BY_WORKER_SQL,
                    {
                        "job_id": job_id,
                        "attempts": disposition.attempts,
                        "failure_class": disposition.failure_class.value,
                        "failure_reason": disposition.failure_reason,
                        "worker_id": self._worker_id,
                        "attempt_no": attempt_no,
                    },
                )
                still_ours = result.rowcount > 0
            if not still_ours:
                # H-4: fencing. No escribimos nada más de un intento que ya
                # no es nuestro (ver la nota gemela en `_finish_success`); no
                # hay ningún asset publicado que considerar aquí -- este
                # camino solo se alcanza tras un fallo, nunca tras
                # `publish_audio` habiendo escrito nada. El temporal propio se
                # purga en el `finally` de `_process_claimed_job`.
                logger.warning(
                    "job_id=%s track_id=%s attempt_no=%d failure_class=%s: "
                    "perdimos el lease antes de poder registrar el fallo; "
                    "el job ya no es nuestro",
                    job_id,
                    claimed.track_id,
                    attempt_no,
                    failure_class.value,
                )
                return False
            await connection.execute(
                _FINISH_JOB_ATTEMPT_SQL,
                {
                    "job_id": job_id,
                    "attempt_no": attempt_no,
                    "error_class": failure_class.value,
                    "error_detail": catalog_reason,
                    "bytes_done": 0,
                },
            )
            await store.record_job_event(
                connection,
                job_id=job_id,
                kind=event_kind,
                from_state=JobState.DOWNLOADING,
                to_state=to_state,
                detail=catalog_reason,
            )
            return True

        self._mark_past_cancellation(job_id, attempt_no)
        closed = await _run_closing_transaction(self._engine, close)
        _log_scheduler_health(scheduler_event)
        if not closed:
            return
        logger.info(
            "job_id=%s track_id=%s attempt_no=%d error_class=%s: %s",
            job_id,
            claimed.track_id,
            attempt_no,
            failure_class.value,
            event_kind,
        )

    async def _finish_cancelled(
        self,
        claimed: ClaimedJob,
        *,
        attempt_no: int,
        downloaded: AcquiredAudio | None = None,
    ) -> None:
        """D-35/ADR-0005 §7.4: el worker aborta en su punto de control. Los
        bytes ya descargados (si los hay) se descartan junto con el
        temporal -- a diferencia de `validating`, que nunca se cancela
        (D-03), aquí el job **no** llegó a validar, así que no hay ningún
        asset que la pool pudiera aprovechar.
        """
        job_id = claimed.id
        # Bytes ya en disco en el momento de cancelar, sólo para que
        # `job_attempt` refleje lo que de verdad se llegó a bajar -- se
        # descartan igual que el resto del temporal, esto no es progreso
        # que sobreviva al intento.
        bytes_done = (
            downloaded.file_path.stat().st_size
            if downloaded is not None and downloaded.file_path.exists()
            else 0
        )
        scheduler_event: object = None

        async def close(connection: AsyncConnection) -> bool:
            nonlocal scheduler_event
            scheduler_event = await _report_to_scheduler(
                connection,
                worker_id=self._worker_id,
                job_id=job_id,
                attempt_no=attempt_no,
                outcome=SchedulerOutcome.NEUTRAL,
            )
            result = await connection.execute(
                _MARK_CANCELLED_SQL,
                {
                    "job_id": job_id,
                    "worker_id": self._worker_id,
                    "attempt_no": attempt_no,
                },
            )
            if result.rowcount == 0:
                # H-4: fencing (ver la nota gemela en `_finish_success`). Los
                # bytes ya descargados nunca pasaron por `publish_audio` en
                # este camino (ver el docstring de arriba: no hay asset que
                # considerar), así que no hay nada que deba sobrevivir salvo
                # el temporal, que se purga en el `finally` de
                # `_process_claimed_job` (es el de este intento).
                logger.warning(
                    "job_id=%s track_id=%s attempt_no=%d: perdimos el lease "
                    "antes de poder registrar la cancelación; el job ya no "
                    "es nuestro",
                    job_id,
                    claimed.track_id,
                    attempt_no,
                )
                return False
            await connection.execute(
                _FINISH_JOB_ATTEMPT_SQL,
                {
                    "job_id": job_id,
                    "attempt_no": attempt_no,
                    "error_class": None,
                    "error_detail": "cancelado cooperativamente",
                    "bytes_done": bytes_done,
                },
            )
            await store.record_job_event(
                connection,
                job_id=job_id,
                kind="cancelled_cooperatively",
                from_state=JobState.DOWNLOADING,
                to_state=JobState.CANCELLED,
            )
            return True

        self._mark_past_cancellation(job_id, attempt_no)
        closed = await _run_closing_transaction(self._engine, close)
        _log_scheduler_health(scheduler_event)
        if not closed:
            return
        logger.info(
            "job_id=%s track_id=%s attempt_no=%d error_class=none: cancelado "
            "cooperativamente",
            job_id,
            claimed.track_id,
            attempt_no,
        )

    # --- Reaper: leases vencidos (ADR-0005 §9) ------------------------------

    async def reap_expired_leases(self) -> int:
        """Recupera todos los jobs cuyo lease ya venció. Devuelve cuántos.

        Un job a la vez, cada uno en su propia transacción corta: así el
        `FOR UPDATE SKIP LOCKED` de cada iteración no mantiene bloqueada
        ninguna fila más tiempo del que tarda su propio `UPDATE`, y varios
        reapers (de varios procesos) pueden correr a la vez sin pisarse --
        el reaper **no** necesita el lock del planificador (ADR-0005 §9).
        """
        recovered = 0
        while await self._reap_one_expired_lease():
            recovered += 1
        return recovered

    _SELECT_EXPIRED_LEASE_JOB_SQL = text(
        "SELECT id, attempts, lease_recoveries, "
        "  (SELECT max(attempt_no) FROM job_attempt "
        "   WHERE job_id = acquisition_job.id AND ended_at IS NULL) AS open_attempt_no "
        "FROM acquisition_job "
        "WHERE state = 'downloading' AND lease_expires_at < now() "
        "ORDER BY lease_expires_at ASC "
        "LIMIT 1 "
        "FOR UPDATE SKIP LOCKED"
    )

    async def _reap_one_expired_lease(self) -> bool:
        async with self._engine.begin() as connection:
            row = (
                await connection.execute(
                    self._SELECT_EXPIRED_LEASE_JOB_SQL
                )
            ).one_or_none()
            if row is None:
                return False
            job_id = row.id
            open_attempt_no = row.open_attempt_no
            disposition = decide_lease_expiry_disposition(
                attempts_before=row.attempts,
                lease_recoveries_before=row.lease_recoveries,
                settings=self._settings,
                random_unit=self._random_unit,
            )
            # D3-B2: el reaper cierra el intento **antes** de tocar el job, y
            # sus sentencias del job no llevan el `EXISTS ... ended_at IS NULL`
            # de los cierres del worker: el job ya está bloqueado por la
            # selección y, con ese `EXISTS`, el intento recién cerrado haría
            # que afectaran 0 filas y el job se quedaría en `downloading` para
            # siempre. Su cierre de intentos sí filtra `ended_at IS NULL`.
            if isinstance(disposition, PoisonDisposition):
                await connection.execute(
                    _CLOSE_OPEN_ATTEMPTS_AT_REAP_SQL,
                    {
                        "job_id": job_id,
                        "error_class": FailureClass.POISON.value,
                        "error_detail": _LEASE_EXPIRED_ATTEMPT_DETAIL,
                    },
                )
                await connection.execute(
                    _MARK_FAILED_BY_REAPER_SQL,
                    {
                        "job_id": job_id,
                        "attempts": row.attempts,
                        "failure_class": FailureClass.POISON.value,
                        "failure_reason": (
                            f"lease vencido {disposition.lease_recoveries} veces sin "
                            "dejar nunca un error; job envenenado"
                        ),
                    },
                )
                await store.record_job_event(
                    connection,
                    job_id=job_id,
                    kind="lease_expired_poison",
                    from_state=JobState.DOWNLOADING,
                    to_state=JobState.FAILED,
                )
                logger.error(
                    "job_id=%s error_class=poison: lease vencido %d veces, job "
                    "envenenado",
                    job_id,
                    disposition.lease_recoveries,
                )
            else:
                await connection.execute(
                    _CLOSE_OPEN_ATTEMPTS_AT_REAP_SQL,
                    {
                        "job_id": job_id,
                        "error_class": FailureClass.TRANSIENT.value,
                        "error_detail": _LEASE_EXPIRED_ATTEMPT_DETAIL,
                    },
                )
                await store.requeue_job_after_lease_expiry(
                    connection,
                    job_id=job_id,
                    attempts=disposition.attempts,
                    lease_recoveries=disposition.lease_recoveries,
                    backoff_seconds=disposition.next_attempt_delay.total_seconds(),
                    failure_class=FailureClass.TRANSIENT.value,
                    failure_reason="lease vencido; el worker no renovó a tiempo",
                )
                await store.record_job_event(
                    connection,
                    job_id=job_id,
                    kind="lease_expired_requeued",
                    from_state=JobState.DOWNLOADING,
                    to_state=JobState.QUEUED,
                )
                logger.warning(
                    "job_id=%s error_class=transient: lease vencido, reencolado "
                    "(lease_recoveries=%d)",
                    job_id,
                    disposition.lease_recoveries,
                )
        # El borrado del temporal es I/O de sistema de ficheros, fuera de la
        # transacción -- no hay "rollback" de un `rmtree`, igual que
        # `publication.py` mantiene el `rename` fuera de la suya.
        # Sólo el temporal del intento vencido (leído antes de cerrarlo): el job
        # ya puede estar reclamado por otro intento con su propio directorio.
        if open_attempt_no is not None:
            _purge_job_tmp_dir(self._tmp_jobs_root, job_id, open_attempt_no)
        return True

    # --- El bucle completo ---------------------------------------------------

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Reclama y procesa jobs hasta el apagado, con el reaper corriendo
        en su propio ritmo (ADR-0028 §7).

        Un único bucle de reclamación pide `slots libres` jobs a la vez y
        lanza cada uno en su propia tarea (con su latido y su `attempt_no`).
        Si tras reclamar quedan slots libres vuelve a llamar sin esperar; con
        la centinela duerme lo que ella diga, pero despierta antes si un slot
        se libera. Un fallo no clasificado de un job se registra en su tarea:
        un solo job roto no puede tumbar al proceso entero, igual que
        `worker/main.py::_run_purge_without_dying` protege la purga.

        Al parar, los jobs en curso terminan (como hacía el slot único); si
        es el propio bucle el cancelado, se cancelan y se esperan.
        """
        slots = self._settings.worker_slots
        running: set[asyncio.Task[None]] = set()
        reaper_task = asyncio.create_task(self._reaper_loop(stop_event))
        try:
            while not stop_event.is_set():
                free_slots = slots - len(running)
                wait_seconds: float | None = None
                if free_slots > 0:
                    try:
                        claim = await _claim_jobs(
                            self._engine,
                            worker_id=self._worker_id,
                            lease_ttl=timedelta(seconds=self._settings.lease_ttl_seconds),
                            max_jobs=free_slots,
                        )
                    except Exception:
                        logger.exception("La reclamación de jobs falló; se reintenta")
                        claim = NothingToClaim(retry_after_seconds=None)
                    if isinstance(claim, NothingToClaim):
                        wait_seconds = self._wait_after_empty_claim(claim)
                    else:
                        for claimed in claim:
                            running.add(asyncio.create_task(self._run_slot(claimed)))
                        if len(running) < slots:
                            continue
                await self._wait_for_change(stop_event, running, wait_seconds)
                running = {task for task in running if not task.done()}
            if running:
                await asyncio.gather(*running)
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            reaper_task.cancel()
            try:
                await reaper_task
            except asyncio.CancelledError:
                pass

    def _wait_after_empty_claim(self, claim: NothingToClaim) -> float:
        poll_seconds = self._settings.job_poll_interval_seconds
        if claim.retry_after_seconds is None:
            return poll_seconds
        return min(max(claim.retry_after_seconds, 0.0), poll_seconds)

    @staticmethod
    async def _wait_for_change(
        stop_event: asyncio.Event,
        running: set[asyncio.Task[None]],
        timeout: float | None,
    ) -> None:
        """Espera a la parada, a que termine algún slot o al `timeout`
        (`None` = sin plazo: sólo despierta por parada o por un slot libre).
        """
        stop_waiter = asyncio.create_task(stop_event.wait())
        try:
            await asyncio.wait(
                {stop_waiter, *running},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            stop_waiter.cancel()

    async def _run_slot(self, claimed: ClaimedJob) -> None:
        """El cuerpo de un slot: nunca propaga (salvo cancelación)."""
        try:
            await self._process_claimed_job(claimed)
        except Exception:
            logger.exception(
                "El job %s falló sin clasificar; se deja al reaper (job_id=%s, "
                "attempt_no=%d)",
                claimed.id,
                claimed.id,
                claimed.attempt_no,
            )

    async def _reaper_loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                recovered = await self.reap_expired_leases()
                if recovered:
                    logger.info("reaper: %d job(s) recuperado(s)", recovered)
            except SQLAlchemyError:
                logger.exception("El reaper de leases vencidos ha fallado")
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self._settings.heartbeat_interval_seconds
                )
            except TimeoutError:
                pass
