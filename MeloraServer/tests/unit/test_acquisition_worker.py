"""`acquisition/worker.py`: backoff, disposición de fallos/leases, progreso
acotado y la máquina de estados de `AcquisitionWorker` (ADR-0005 §8, §9, §11).

Sin red y sin base de datos real: las funciones puras (a-d) se prueban sin
ningún doble; la máquina de estados (e) sustituye `AudioSource` por un doble
en memoria y el motor/conexión por un doble que sólo registra qué SQL se
ejecutó -- igual que `test_acquisition_withdraw.py` hace con `store.py`. Las
funciones privadas de reclamación/lease/progreso (`_claim_next_job`,
`_load_job_input`, `_set_phase`, `_is_cancel_requested`, `_renew_lease`) se
sustituyen entero por dobles: su SQL ya está auditado y verificado aparte
(ver el docstring del módulo), y lo que aquí importa es qué decide
`AcquisitionWorker` con su resultado, no si ese SQL en sí es correcto.
"""

from __future__ import annotations

import json
import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import store, worker
from melora.acquisition.models import FAILURE_CATALOG_MESSAGES, FailureClass, RETRYABLE_FAILURES
from melora.acquisition.settings import WorkerBackoffSettings, WorkerSettings
from melora.acquisition.worker import (
    AcquisitionWorker,
    ClaimedJob,
    JobInput,
    LatestProgressWriter,
    LeaseRequeueDisposition,
    PoisonDisposition,
    ProgressThrottle,
    RetryDisposition,
    TerminalFailureDisposition,
    compute_backoff,
    decide_failure_disposition,
    decide_lease_expiry_disposition,
)
from melora.providers.audio_source import AcquiredAudio, AcquisitionProgress
from melora.providers.audio_source import AudioSourceError

# ---------------------------------------------------------------------------
# a) compute_backoff (L133) -- ADR-0005 §8
# ---------------------------------------------------------------------------

_BACKOFF = WorkerBackoffSettings(
    base_seconds=30.0, cap_seconds=1800.0, jitter_fraction=0.2,
)


def _no_jitter() -> float:
    """`random_unit` en el punto medio: `(0.5*2-1) == 0`, jitter nulo."""
    return 0.5


def test_backoff_crece_exponencialmente_antes_del_techo() -> None:
    """Mutación que esto detecta: cambiar `2**exponent` por algo lineal, o
    usar `attempt_no` en vez de `attempt_no - 1` como exponente.
    """
    seconds = [
        compute_backoff(
            attempt_no=n, settings=_BACKOFF, random_unit=_no_jitter
        ).total_seconds()
        for n in (1, 2, 3, 4)
    ]
    assert seconds == [30.0, 60.0, 120.0, 240.0]


def test_backoff_respeta_el_techo() -> None:
    """Mutación: quitar el `min(raw_seconds, settings.cap_seconds)`."""
    seconds = compute_backoff(
        attempt_no=10,
        settings=_BACKOFF,
        random_unit=_no_jitter,
    ).total_seconds()
    assert seconds == 1800.0


def test_jitter_se_queda_dentro_de_la_fraccion() -> None:
    """Con el valor ya topado en 1800 s y ±20 % de jitter, el resultado nunca
    sale de `[1440, 2160]`. Mutación: aplicar el jitter sobre `raw_seconds`
    en vez de sobre `capped_seconds`, o usar una fracción fija distinta.
    """
    lower = compute_backoff(
        attempt_no=10, settings=_BACKOFF, random_unit=lambda: 0.0
    ).total_seconds()
    upper = compute_backoff(
        attempt_no=10, settings=_BACKOFF, random_unit=lambda: 1.0
    ).total_seconds()
    assert lower == pytest.approx(1800.0 * 0.8)
    assert upper == pytest.approx(1800.0 * 1.2)



# ---------------------------------------------------------------------------
# b) decide_failure_disposition (L195) -- ADR-0005 §8
# ---------------------------------------------------------------------------

_WORKER_SETTINGS = WorkerSettings(max_attempts=5, backoff=_BACKOFF)


@pytest.mark.parametrize("failure_class", list(FailureClass))
def test_cada_clase_de_fallo_con_cupo_decide_segun_retryable_failures(
    failure_class: FailureClass,
) -> None:
    """Parametrizado sobre **todo** el enum: una clase nueva que `models.py`
    añada sin decidir su política aparecerá aquí y hará fallar la prueba al
    no estar cubierta por ninguna rama explícita de `RETRYABLE_FAILURES`
    (la prueba en sí no falla por eso -- lo que sí detecta es una
    inconsistencia entre esta función y esa fuente de verdad). Mutación:
    invertir `failure_class in RETRYABLE_FAILURES` en `decide_failure_disposition`.
    """
    disposition = decide_failure_disposition(
        attempts_before=0,
        failure_class=failure_class,
        failure_reason="motivo",
        settings=_WORKER_SETTINGS,
        random_unit=_no_jitter,
    )
    if failure_class in RETRYABLE_FAILURES:
        assert isinstance(disposition, RetryDisposition)
        assert disposition.attempts == 1
    else:
        assert isinstance(disposition, TerminalFailureDisposition)
        assert disposition.attempts == 1


def test_reintentable_sin_cupo_restante_es_terminal_a_la_primera() -> None:
    """`max_attempts=5`: con `attempts_before=4`, `attempts_after=5` ya no es
    `< 5` -- cupo agotado, pasa a terminal aunque la clase sea reintentable.
    Mutación: usar `<=` en vez de `<` (dejaría reintentar un intento de más).
    """
    disposition = decide_failure_disposition(
        attempts_before=4,
        failure_class=FailureClass.TRANSIENT,
        failure_reason="motivo",
        settings=_WORKER_SETTINGS,
        random_unit=_no_jitter,
    )
    assert isinstance(disposition, TerminalFailureDisposition)
    assert disposition.attempts == 5


def test_reintentable_con_cupo_justo_antes_del_limite_sigue_reintentando() -> None:
    """El límite exacto importa, no sólo los extremos: `attempts_before=3`
    (uno menos que el caso anterior) todavía tiene cupo.
    """
    disposition = decide_failure_disposition(
        attempts_before=3,
        failure_class=FailureClass.TRANSIENT,
        failure_reason="motivo",
        settings=_WORKER_SETTINGS,
        random_unit=_no_jitter,
    )
    assert isinstance(disposition, RetryDisposition)
    assert disposition.attempts == 4


def test_no_reintentable_es_terminal_a_la_primera_aunque_haya_cupo() -> None:
    """`not_found` nunca se reintenta, aunque `attempts_before=0` tenga todo
    el cupo disponible. Mutación: ignorar `RETRYABLE_FAILURES` y decidir sólo
    por cupo.
    """
    disposition = decide_failure_disposition(
        attempts_before=0,
        failure_class=FailureClass.NOT_FOUND,
        failure_reason="motivo",
        settings=_WORKER_SETTINGS,
        random_unit=_no_jitter,
    )
    assert isinstance(disposition, TerminalFailureDisposition)


# ---------------------------------------------------------------------------
# c) decide_lease_expiry_disposition (L250) -- ADR-0005 §8
# ---------------------------------------------------------------------------

_LEASE_SETTINGS = WorkerSettings(max_lease_recoveries=3, backoff=_BACKOFF)


@pytest.mark.parametrize(
    "lease_recoveries_before,expected_type",
    [
        (0, LeaseRequeueDisposition),
        (1, LeaseRequeueDisposition),
        (2, LeaseRequeueDisposition),  # 2 -> 3, al límite exacto, todavía requeue
        (3, PoisonDisposition),  # 3 -> 4, supera el límite, poison
        (4, PoisonDisposition),
    ],
)
def test_limite_exacto_de_recuperaciones_de_lease(
    lease_recoveries_before: int, expected_type: type
) -> None:
    """El contador se prueba uno a uno alrededor del límite, no sólo en los
    extremos: un error de "uno de más/uno de menos" en `>` vs `>=` es
    justamente el fallo típico de un contador. Mutación: cambiar `>` por
    `>=` en `decide_lease_expiry_disposition` (L263).
    """
    disposition = decide_lease_expiry_disposition(
        attempts_before=0,
        lease_recoveries_before=lease_recoveries_before,
        settings=_LEASE_SETTINGS,
        random_unit=_no_jitter,
    )
    assert isinstance(disposition, expected_type)
    assert disposition.lease_recoveries == lease_recoveries_before + 1


def test_requeue_de_lease_vencido_usa_backoff_de_clase_transient() -> None:
    """ADR-0005 §8: la clase de la recuperación de lease es `transient`, no
    la que tuviera el job antes. Se comprueba indirectamente: con
    `attempts_before=0` el backoff resultante es el de `attempt_no=1` sin
    suelo de `rate_limited` (30 s), igual que cualquier `transient`.
    Mutación: pasar `FailureClass.RATE_LIMITED` en vez de `TRANSIENT` a
    `compute_backoff` dentro de `decide_lease_expiry_disposition`.
    """
    disposition = decide_lease_expiry_disposition(
        attempts_before=0,
        lease_recoveries_before=0,
        settings=_LEASE_SETTINGS,
        random_unit=_no_jitter,
    )
    assert isinstance(disposition, LeaseRequeueDisposition)
    assert disposition.next_attempt_delay.total_seconds() == 30.0


# ---------------------------------------------------------------------------
# d) ProgressThrottle (L281) -- ADR-0005 §11
# ---------------------------------------------------------------------------


class _FakeMonotonic:
    """Reloj manual: el valor sólo cambia cuando la prueba lo decide."""

    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


def _progress(*, downloaded: int | None, total: int | None) -> AcquisitionProgress:
    return AcquisitionProgress(
        downloaded_bytes=downloaded, total_bytes=total, speed_bps=None, eta_s=None
    )


def test_el_primer_punto_siempre_se_escribe() -> None:
    """No hay 'antes' con qué comparar. Mutación: devolver `False` cuando
    `_last_written_at` es `None`.
    """
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0)
    assert throttle.should_write(_progress(downloaded=0, total=100)) is True


def test_no_escribe_si_no_paso_el_intervalo_ni_el_porcentaje() -> None:
    """Mutación: usar `or` en vez de la combinación correcta, o comparar con
    `>` en vez de `>=` en el intervalo/porcentaje.
    """
    clock = _FakeMonotonic()
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0, monotonic=clock)
    throttle.record_write(_progress(downloaded=10, total=100))  # 10 %

    clock.value = 0.5  # no ha pasado 1 s
    assert throttle.should_write(_progress(downloaded=12, total=100)) is False  # +2 %, <5 %


def test_escribe_al_pasar_el_intervalo_aunque_el_porcentaje_no_avance() -> None:
    clock = _FakeMonotonic()
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0, monotonic=clock)
    throttle.record_write(_progress(downloaded=10, total=100))

    clock.value = 1.0  # pasó exactamente el intervalo
    assert throttle.should_write(_progress(downloaded=10, total=100)) is True  # 0 % de avance


def test_escribe_al_pasar_el_porcentaje_aunque_no_haya_pasado_el_segundo() -> None:
    """Dispara aunque no haya pasado el segundo: la segunda condición se
    comprueba de forma independiente de la primera.
    """
    clock = _FakeMonotonic()
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0, monotonic=clock)
    throttle.record_write(_progress(downloaded=10, total=100))  # 10 %

    clock.value = 0.1  # muy por debajo del segundo
    assert throttle.should_write(_progress(downloaded=16, total=100)) is True  # +6 % >= 5 %


def test_bytes_total_desconocido_no_se_cuelga_ni_divide_por_cero() -> None:
    """`total_bytes` en `None`/`0` cae al criterio de tiempo sin lanzar.
    Mutación: calcular el porcentaje sin comprobar `not progress.total_bytes`.
    """
    clock = _FakeMonotonic()
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0, monotonic=clock)
    throttle.record_write(_progress(downloaded=None, total=None))

    clock.value = 0.1
    assert throttle.should_write(_progress(downloaded=None, total=0)) is False
    clock.value = 1.0
    assert throttle.should_write(_progress(downloaded=None, total=0)) is True


# ---------------------------------------------------------------------------
# e) La máquina de estados de AcquisitionWorker
# ---------------------------------------------------------------------------


class _ExecResult:
    def __init__(self, row: Any = None, scalar: Any = None, rowcount: int = 1) -> None:
        self._row = row
        self._scalar = scalar
        #: H-4: el equivalente, en este doble, del `rowcount` real que
        #: SQLAlchemy da tras un `UPDATE`. Por defecto `1` ("la fila sí se
        #: tocó") para que las pruebas que no son sobre *fencing* no tengan
        #: que preocuparse de esto -- solo las pruebas de H-4 lo fuerzan a `0`
        #: a través de `_RecordingConnection(fenced_writes_match=False)`.
        self.rowcount = rowcount

    def one_or_none(self) -> Any:
        return self._row

    def scalar_one(self) -> Any:
        return self._scalar


#: H-4, arreglo de mutación (informe de este encargo): el doble solía decidir
#: si una sentencia estaba fenced buscando "locked_by = :worker_id" en su
#: propio texto -- es decir, derivaba su comportamiento del mismo SQL que la
#: prueba debía vigilar. Medido por mutación: quitar sólo "AND state =
#: 'downloading'" de `_MARK_AVAILABLE_SQL` (dejando intacto el
#: "locked_by = :worker_id" del que depende esa búsqueda) no cambiaba en
#: nada la clasificación del doble, así que la prueba de fencing seguía en
#: verde con una condición de la vida real debilitada.
#:
#: El arreglo: identificar las cuatro sentencias fenced por **identidad del
#: objeto** `text()` que ya expone el módulo de producción, nunca por su
#: contenido. Esto hace honesto lo que esta prueba puede afirmar -- cómo
#: reacciona `AcquisitionWorker` a un `rowcount` dado, no si el SQL real
#: todavía tiene el `WHERE` correcto -- y es inmune a cualquier mutación del
#: texto de la sentencia, incluida la que delató el problema. Lo que esta
#: prueba ya no puede ver (que el propio SQL siga filtrando por
#: `locked_by`/`state` de verdad) lo cubre, para `_MARK_FAILED_BY_WORKER_SQL`,
#: la prueba de integración `test_fencing_en_mark_failed_lo_impone_postgres_de_verdad`
#: (`tests/integration/test_acquisition_worker_chain.py`), contra PostgreSQL
#: real y sin ningún doble que fingir.
_FENCED_STATEMENTS = (
    worker._MARK_AVAILABLE_SQL,
    worker._MARK_FAILED_BY_WORKER_SQL,
    worker._MARK_CANCELLED_SQL,
    store._RETRY_AFTER_TRANSIENT_FAILURE_SQL,
)


class _RecordingConnection:
    """Registra cada `execute()` como `(texto_sql, params)`.

    No ejecuta SQL de verdad -- el SQL de este módulo ya está auditado
    (ver el docstring de `worker.py`); lo único que hace falta aquí es saber
    *a qué fila/estado* apuntó cada llamada, y el texto de un `text()` de
    SQLAlchemy ya lo dice sin necesitar un motor de verdad.
    """

    def __init__(
        self,
        *,
        expired_lease_rows: list[Any] | None = None,
        fenced_writes_match: bool = True,
        report_event: Any = None,
        report_error: BaseException | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        #: S3c: lo que devuelve `melora_scheduler_report` (evento de salud), o
        #: la excepción que lanza (p. ej. `MLR02`).
        self._report_event = report_event
        self._report_error = report_error
        self._expired_lease_rows = list(expired_lease_rows or [])
        # H-4: si `False`, cualquiera de `_FENCED_STATEMENTS` (ver su
        # comentario arriba sobre por qué se reconocen por identidad y no por
        # texto) simula "el job ya tiene otro `locked_by`": devuelve
        # `rowcount=0`, como haría Postgres si el `WHERE` no encontrara
        # ninguna fila que encajara.
        self._fenced_writes_match = fenced_writes_match

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _ExecResult:
        sql_text = str(stmt)
        self.calls.append((sql_text, dict(params or {})))
        if "SELECT id, attempts, lease_recoveries" in sql_text:
            row = self._expired_lease_rows.pop(0) if self._expired_lease_rows else None
            return _ExecResult(row)
        if any(stmt is fenced for fenced in _FENCED_STATEMENTS):
            return _ExecResult(rowcount=1 if self._fenced_writes_match else 0)
        return _ExecResult(None)

    async def scalar(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((str(stmt), dict(params or {})))
        if stmt is worker._SCHEDULER_REPORT_SQL:
            if self._report_error is not None:
                raise self._report_error
            return self._report_event
        return None

    def has_call(self, substring: str) -> bool:
        return any(substring in sql_text for sql_text, _ in self.calls)


class _Transaction:
    def __init__(self, connection: _RecordingConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _RecordingConnection:
        return self._connection

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _RecordingEngine:
    def __init__(
        self,
        *,
        expired_lease_rows: list[Any] | None = None,
        fenced_writes_match: bool = True,
        report_event: Any = None,
        report_error: BaseException | None = None,
    ) -> None:
        self.connection = _RecordingConnection(
            expired_lease_rows=expired_lease_rows,
            fenced_writes_match=fenced_writes_match,
            report_event=report_event,
            report_error=report_error,
        )

    def begin(self) -> _Transaction:
        return _Transaction(self.connection)

    def connect(self) -> _Transaction:
        return _Transaction(self.connection)

    def has_call(self, substring: str) -> bool:
        return self.connection.has_call(substring)


class _FakeAudioSource:
    """Doble de `AudioSource`: sólo implementa `acquire`, que es lo único que
    `AcquisitionWorker` usa en estas pruebas.
    """

    def __init__(self, *, error: Exception | None = None, impl: Any = None) -> None:
        self.acquire_calls = 0
        self._error = error
        self._impl = impl

    async def probe(self, video_id: str) -> Any:  # pragma: no cover - no usado aquí
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        self.acquire_calls += 1
        if self._impl is not None:
            return await self._impl(request, on_progress)
        if self._error is not None:
            raise self._error
        return AcquiredAudio(file_path=Path("/ruta/que/no/existe"))


def _claimed(attempts: int = 0) -> ClaimedJob:
    return ClaimedJob(
        id=uuid.uuid4(), track_id=uuid.uuid4(), variant_key="default", attempts=attempts, attempt_no=7
    )


def _patch_claim_and_input(
    monkeypatch: pytest.MonkeyPatch,
    claimed: ClaimedJob,
    *,
    is_cancel_requested: Any = False,
) -> None:
    monkeypatch.setattr(worker, "_claim_next_job", AsyncMock(return_value=claimed))
    monkeypatch.setattr(
        worker,
        "_load_job_input",
        AsyncMock(return_value=JobInput(video_id="abc123", expected_duration_ms=180_000)),
    )
    monkeypatch.setattr(worker, "_set_phase", AsyncMock())
    if isinstance(is_cancel_requested, list):
        monkeypatch.setattr(worker, "_is_cancel_requested", AsyncMock(side_effect=is_cancel_requested))
    else:
        monkeypatch.setattr(worker, "_is_cancel_requested", AsyncMock(return_value=is_cancel_requested))
    monkeypatch.setattr(store, "record_job_event", AsyncMock())


@pytest.mark.parametrize("failure_class", list(FailureClass))
async def test_un_fallo_de_cada_clase_lleva_al_job_al_estado_que_dice_la_disposicion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure_class: FailureClass
) -> None:
    """Mutación que esto detecta: que `_finish_failure` ignore la disposición
    y siempre ejecute `_MARK_FAILED_BY_WORKER_SQL` (o siempre
    `store.retry_job_after_transient_failure`),
    o que la ruta de reintentable/terminal se invierta para alguna clase.
    """
    claimed = _claimed(attempts=0)
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource(error=AudioSourceError("boom", failure_class=failure_class))
    w = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    claimed_something = await w.run_once()

    assert claimed_something is True
    if failure_class in RETRYABLE_FAILURES:
        assert engine.has_call("state = 'queued'")
        assert not engine.has_call("state = 'failed'")
    else:
        assert engine.has_call("state = 'failed'")
        assert not engine.has_call("state = 'queued'")


async def test_reintentable_sin_cupo_termina_en_failed_en_run_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Igual que el test de `decide_failure_disposition`, pero a través del
    flujo completo: `attempts=4` con `max_attempts=5` agota el cupo aunque la
    clase sea reintentable.
    """
    claimed = _claimed(attempts=4)
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource(
        error=AudioSourceError("boom", failure_class=FailureClass.TRANSIENT)
    )
    w = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    await w.run_once()

    assert engine.has_call("state = 'failed'")


# ---------------------------------------------------------------------------
# Plazo global por intento (hallazgo de revisión de código, m13-download.md
# §4.6): un `AudioSource.acquire()` que se cuelga -- nunca lanza, nunca
# termina -- no puede bloquear el job para siempre: sin plazo, el *heartbeat*
# sigue renovando el lease mientras el proceso viva, y como el worker procesa
# un job a la vez, eso detiene la cola entera de la instancia.
# ---------------------------------------------------------------------------


async def test_acquire_colgado_vence_el_plazo_global_y_se_clasifica_transient(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación que esto detecta: quitar el `asyncio.wait_for` de
    `_run_attempt` (o dejar de engancharlo a `settings.acquire_timeout_seconds`)
    hace que `acquire` nunca vuelva -- esta prueba lo nota porque el
    `asyncio.wait_for` *exterior* (puesto para que un fallo del arreglo no
    cuelgue la batería entera) agota sus 2 s y el `run_once()` interior nunca
    llega a reencolar nada.
    """
    claimed = _claimed(attempts=0)
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine()

    async def _never_finishes(request: Any, on_progress: Any) -> AcquiredAudio:
        # Un yt-dlp colgado no lanza ni devuelve nunca -- se simula con una
        # espera que nada va a despertar salvo la cancelación del plazo.
        await asyncio.Event().wait()
        raise AssertionError("no debería llegar aquí")  # pragma: no cover

    audio_source = _FakeAudioSource(impl=_never_finishes)
    settings = WorkerSettings(
        max_attempts=5, backoff=_BACKOFF, acquire_timeout_seconds=0.05
    )
    w = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=settings,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    claimed_something = await asyncio.wait_for(w.run_once(), timeout=2.0)

    assert claimed_something is True
    # Reintentable: un cuelgue puede ser pasajero (igual que el 403
    # anti-bot) -- si se repite, agota los intentos y acaba terminal por el
    # camino normal, no por una clase nueva inventada para este caso.
    assert engine.has_call("state = 'queued'")
    assert not engine.has_call("state = 'failed'")


# ---------------------------------------------------------------------------
# H-2 (auditoría de seguridad M13): `failure_reason` nunca lleva el texto
# crudo de un subproceso externo (yt-dlp/ffprobe) -- solo el mensaje de
# catálogo de la clase. El detalle crudo solo puede verse en el log, a nivel
# debug.
# ---------------------------------------------------------------------------


def test_el_catalogo_de_mensajes_cubre_todas_las_clases_de_fallo() -> None:
    """Guarda de completitud: un miembro nuevo de `FailureClass` sin entrada
    en `FAILURE_CATALOG_MESSAGES` lanzaría `KeyError` dentro de
    `_finish_failure` en producción, la primera vez que ese fallo ocurriera
    de verdad -- esta prueba lo detecta en CI en vez de en un worker real.
    """
    assert set(FAILURE_CATALOG_MESSAGES) == set(FailureClass)


async def test_fallo_persiste_el_mensaje_de_catalogo_no_el_detalle_crudo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """El detalle crudo se modela aquí con un `stderr` que, si se persistiera
    tal cual (el fallo que esta prueba cierra), nombraría una ruta interna
    del servidor y el propio `job_id` dentro de ella -- igual que puede
    nombrar un fichero de cookies o un token el día que D-29 traiga
    credenciales de instancia. Lo que tiene que llegar a las tres columnas
    (`acquisition_job.failure_reason`, `job_attempt.error_detail`,
    `job_event.detail`) es el mensaje de catálogo de la clase; el texto
    crudo solo puede aparecer en el log del worker, a nivel `debug`.
    """
    claimed = _claimed(attempts=0)
    job_id = claimed.id
    raw_detail = (
        f"yt-dlp no pudo adquirir abc123: ERROR: Destination: "
        f"/data/tmp/jobs/{job_id}/abc123.webm: Permission denied"
    )
    _patch_claim_and_input(monkeypatch, claimed)
    record_job_event_mock = store.record_job_event
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource(
        error=AudioSourceError(raw_detail, failure_class=FailureClass.NOT_FOUND)
    )
    w = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    with caplog.at_level("DEBUG", logger="melora.acquisition.worker"):
        await w.run_once()

    catalog_message = FAILURE_CATALOG_MESSAGES[FailureClass.NOT_FOUND]

    mark_failed_params = next(
        params for sql, params in engine.connection.calls if "state = 'failed'" in sql
    )
    assert mark_failed_params["failure_reason"] == catalog_message
    finish_attempt_params = next(
        params for sql, params in engine.connection.calls if "error_detail = :error_detail" in sql
    )
    assert finish_attempt_params["error_detail"] == catalog_message

    assert record_job_event_mock.call_args.kwargs["detail"] == catalog_message

    # Ninguna de las tres columnas persistidas lleva el detalle crudo ni la
    # ruta interna que contiene.
    for persisted in (
        mark_failed_params["failure_reason"],
        finish_attempt_params["error_detail"],
        record_job_event_mock.call_args.kwargs["detail"],
    ):
        assert str(job_id) not in persisted
        assert "/data/tmp/jobs" not in persisted

    # El detalle crudo sigue siendo visible, pero solo en el log, y solo a
    # nivel debug -- nunca en una columna que una ruta HTTP pueda devolver.
    debug_records = [r for r in caplog.records if r.levelname == "DEBUG"]
    assert any(raw_detail in r.getMessage() for r in debug_records)


async def test_cancelacion_antes_de_adquirir_no_llama_a_acquire(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """D-35/ADR-0005 §7.4: si ya estaba cancelado al primer punto de control,
    ni siquiera se llama a `acquire`. Mutación: comprobar la cancelación
    después de descargar en vez de antes.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed, is_cancel_requested=True)
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    assert audio_source.acquire_calls == 0
    assert engine.has_call("state = 'cancelled'")


async def test_cancelacion_despues_de_adquirir_descarta_los_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Segundo punto de control: no cancelado antes de descargar, cancelado
    después. El job cierra como `cancelled`, nunca como `available`.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed, is_cancel_requested=[False, True])
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    assert audio_source.acquire_calls == 1
    assert engine.has_call("state = 'cancelled'")
    assert not engine.has_call("state = 'available'")


async def test_un_job_en_validating_no_se_aborta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """D-03: pasado el segundo punto de control (ya con los bytes en disco),
    `_finish_success`/la publicación no vuelve a comprobar `cancel_requested`
    -- los bytes ya descargados benefician a toda la pool.

    Se fuerza con `side_effect` de sólo dos elementos: si el código añadiera
    una tercera comprobación de cancelación dentro de `_finish_success`, el
    `AsyncMock` se quedaría sin valores y la prueba fallaría con un error en
    vez de pasar en silencio. Mutación: añadir una comprobación de
    `cancel_requested` entre `acquire` y la publicación.
    """
    claimed = _claimed()
    is_cancel_mock = AsyncMock(side_effect=[False, False])
    monkeypatch.setattr(worker, "_claim_next_job", AsyncMock(return_value=claimed))
    monkeypatch.setattr(
        worker,
        "_load_job_input",
        AsyncMock(return_value=JobInput(video_id="abc123", expected_duration_ms=180_000)),
    )
    monkeypatch.setattr(worker, "_set_phase", AsyncMock())
    monkeypatch.setattr(worker, "_is_cancel_requested", is_cancel_mock)
    monkeypatch.setattr(store, "record_job_event", AsyncMock())
    monkeypatch.setattr(worker, "_publication_is_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(
        worker,
        "publish_audio",
        AsyncMock(
            return_value=SimpleNamespace(
                asset_id=uuid.uuid4(), reused_existing_asset=False, byte_size=0
            )
        ),
    )
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    assert is_cancel_mock.await_count == 2
    assert engine.has_call("state = 'available'")
    assert not engine.has_call("state = 'cancelled'")


async def test_el_heartbeat_renueva_el_lease_y_se_cancela_al_acabar_el_intento(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """ADR-0005 §9: el heartbeat renueva mientras la descarga está en curso y
    se cancela (sin dejar la tarea viva) en cuanto el intento termina.
    Mutación: no cancelar `heartbeat_task` en el `finally` de
    `_process_claimed_job`, o no esperarlo tras cancelarlo.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_publication_is_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(
        worker,
        "publish_audio",
        AsyncMock(
            return_value=SimpleNamespace(
                asset_id=uuid.uuid4(), reused_existing_asset=False, byte_size=0
            )
        ),
    )
    renew_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(worker, "_renew_lease", renew_mock)
    engine = _RecordingEngine()

    async def _slow_acquire(request: Any, on_progress: Any = None) -> AcquiredAudio:
        await asyncio.sleep(0.05)
        return AcquiredAudio(file_path=Path("/ruta/que/no/existe"))

    audio_source = _FakeAudioSource(impl=_slow_acquire)
    settings = WorkerSettings(heartbeat_interval_seconds=0.01, backoff=_BACKOFF)
    w = AcquisitionWorker(engine=engine, audio_source=audio_source, settings=settings, tmp_jobs_root=tmp_path)

    tasks_before = asyncio.all_tasks()
    await w.run_once()
    tasks_after = asyncio.all_tasks()

    assert renew_mock.await_count >= 1
    assert renew_mock.await_args.kwargs["attempt_no"] == claimed.attempt_no
    assert tasks_after - tasks_before == set()
    assert engine.has_call("state = 'available'")


async def test_bytes_done_del_camino_de_exito_usa_el_tamano_publicado_no_un_stat_tras_el_rename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regresión del bug medido en `worker.py::_finish_success`: `publish_audio`
    hace `os.replace(acquired.file_path, destino)` **antes** de devolver, así
    que para cuando `_finish_success` calculaba `bytes_done` la ruta de
    `acquired.file_path` ya no existía -- `acquired.file_path.stat().st_size
    if acquired.file_path.exists() else 0` daba siempre `0` tras una descarga
    correcta.

    Aquí el doble de `publish_audio` borra el fichero (mismo efecto que el
    `rename` real) antes de devolver, exactamente como lo haría el real. Si
    `_finish_success` volviera a medir del disco en vez de usar
    `published.byte_size`, `bytes_done` daría `0` en vez del tamaño publicado
    y esta prueba lo detectaría.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)

    downloaded_file = tmp_path / "descargado.webm"
    downloaded_file.write_bytes(b"contenido de prueba, el tamano real es irrelevante aqui")

    #: Deliberadamente distinto tanto de 0 como del tamaño real del fichero
    #: de arriba: si la prueba viera ese número, sabríamos que viene de
    #: `published.byte_size` y no de una medición alternativa cualquiera.
    _PUBLISHED_BYTE_SIZE = 999_999

    async def _fake_publish_audio(connection: Any, **kwargs: Any) -> Any:
        # Mismo efecto observable que el `os.replace` real: el fichero deja
        # de existir en la ruta que tenía `acquired.file_path`.
        downloaded_file.unlink()
        return SimpleNamespace(
            asset_id=uuid.uuid4(),
            reused_existing_asset=False,
            byte_size=_PUBLISHED_BYTE_SIZE,
        )

    monkeypatch.setattr(worker, "_publication_is_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(worker, "publish_audio", _fake_publish_audio)

    async def _acquire_writing_file(request: Any, on_progress: Any = None) -> AcquiredAudio:
        return AcquiredAudio(file_path=downloaded_file)

    engine = _RecordingEngine()
    audio_source = _FakeAudioSource(impl=_acquire_writing_file)
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    finish_attempt_calls = [
        params for sql_text, params in engine.connection.calls if "bytes_done = :bytes_done" in sql_text
    ]
    assert len(finish_attempt_calls) == 1
    assert finish_attempt_calls[0]["bytes_done"] == _PUBLISHED_BYTE_SIZE


# ---------------------------------------------------------------------------
# f) H-4 (auditoría de seguridad M13): fencing de lease en las sentencias de
# transición del worker.
#
# Las cuatro pruebas de abajo comparten la misma forma: `_RecordingEngine(
# fenced_writes_match=...)` decide si la sentencia fenced de turno "encuentra"
# la fila (mismo `locked_by`, el caso normal) o no (`locked_by` ajeno -- el
# escenario que H-5 hace probable: el lease venció mientras la descarga iba
# bien, el reaper ya reencoló el job, y este worker, que seguía bloqueado,
# llega tarde a escribir su resultado). Con `fenced_writes_match=False` se
# afirma la mitad "no escribe nada": ni `job_attempt` ni `job_event` de un
# intento que ya no es nuestro, y tampoco se purga el temporal (puede ser ya
# el de otro intento en marcha). Con `True` -- la contraprueba, para que lo
# anterior no se cumpla trivialmente por no escribir nunca -- el camino de
# siempre sigue intacto: si las pruebas solo comprobaran el caso `False`, un
# `_finish_*` que nunca escribiera nada (un bug mucho más grave) las pasaría
# igual.
# ---------------------------------------------------------------------------


def _assert_attempt_closed_only_when_still_ours(
    *,
    engine: "_RecordingEngine",
    record_job_event_mock: AsyncMock,
    job_dir: Path,
    fenced_writes_match: bool,
) -> None:
    finish_attempt_calls = [
        params for sql_text, params in engine.connection.calls if "bytes_done = :bytes_done" in sql_text
    ]
    if fenced_writes_match:
        assert len(finish_attempt_calls) == 1, (
            "con el locked_by propio, el intento sí debe cerrarse en job_attempt"
        )
        assert record_job_event_mock.await_count == 1
    else:
        assert finish_attempt_calls == [], (
            "con locked_by ajeno, no debe escribirse job_attempt de un intento "
            "que ya no es nuestro"
        )
        assert record_job_event_mock.await_count == 0
    # F14: el temporal es del intento (`<job_id>/<attempt_no>`), así que se
    # purga también cuando el fencing corta el cierre.
    assert not job_dir.exists(), "el temporal del intento propio se purga siempre"


@pytest.mark.parametrize("fenced_writes_match", [True, False])
async def test_fencing_en_mark_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fenced_writes_match: bool
) -> None:
    """`_MARK_AVAILABLE_SQL`, camino de éxito. El asset que `publish_audio`
    ya "publicó" (aquí, un doble) no se deshace nunca -- eso no es lo que
    esta prueba comprueba (no hay `audio_asset`/`track_asset` de verdad en
    este doble); lo que sí comprueba es que, sin el `locked_by` propio, no se
    escribe el resto del cierre del intento.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    record_job_event_mock = AsyncMock()
    monkeypatch.setattr(store, "record_job_event", record_job_event_mock)
    monkeypatch.setattr(
        worker,
        "publish_audio",
        AsyncMock(
            return_value=SimpleNamespace(
                asset_id=uuid.uuid4(), reused_existing_asset=False, byte_size=123
            )
        ),
    )
    job_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    job_dir.mkdir(parents=True)
    (job_dir / "en_progreso.part").write_bytes(b"x")

    engine = _RecordingEngine(fenced_writes_match=fenced_writes_match)
    audio_source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    _assert_attempt_closed_only_when_still_ours(
        engine=engine,
        record_job_event_mock=record_job_event_mock,
        job_dir=job_dir,
        fenced_writes_match=fenced_writes_match,
    )


@pytest.mark.parametrize("fenced_writes_match", [True, False])
async def test_fencing_en_mark_failed_por_el_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fenced_writes_match: bool
) -> None:
    """`_MARK_FAILED_BY_WORKER_SQL`, fallo terminal (no reintentable: aquí
    `FailureClass.VALIDATION`, fuera de `RETRYABLE_FAILURES`)."""
    claimed = _claimed(attempts=0)
    _patch_claim_and_input(monkeypatch, claimed)
    record_job_event_mock = AsyncMock()
    monkeypatch.setattr(store, "record_job_event", record_job_event_mock)
    job_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    job_dir.mkdir(parents=True)

    engine = _RecordingEngine(fenced_writes_match=fenced_writes_match)
    audio_source = _FakeAudioSource(
        error=AudioSourceError("boom", failure_class=FailureClass.VALIDATION)
    )
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    _assert_attempt_closed_only_when_still_ours(
        engine=engine,
        record_job_event_mock=record_job_event_mock,
        job_dir=job_dir,
        fenced_writes_match=fenced_writes_match,
    )


@pytest.mark.parametrize("fenced_writes_match", [True, False])
async def test_fencing_en_retry_tras_fallo_transitorio(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fenced_writes_match: bool
) -> None:
    """`store.retry_job_after_transient_failure`, fallo reintentable con
    cupo (`FailureClass.TRANSIENT`, dentro de `RETRYABLE_FAILURES`)."""
    claimed = _claimed(attempts=0)
    _patch_claim_and_input(monkeypatch, claimed)
    record_job_event_mock = AsyncMock()
    monkeypatch.setattr(store, "record_job_event", record_job_event_mock)
    job_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    job_dir.mkdir(parents=True)

    engine = _RecordingEngine(fenced_writes_match=fenced_writes_match)
    audio_source = _FakeAudioSource(
        error=AudioSourceError("boom", failure_class=FailureClass.TRANSIENT)
    )
    w = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    await w.run_once()

    # La sentencia de reencolado se invoca siempre -- lo que varía con el
    # fencing no es si se llama, sino si de verdad escribe algo (su
    # `rowcount`, que decide `_RecordingConnection`) y, por tanto, si el resto
    # del cierre del intento sigue adelante.
    assert engine.has_call("state = 'queued'")
    _assert_attempt_closed_only_when_still_ours(
        engine=engine,
        record_job_event_mock=record_job_event_mock,
        job_dir=job_dir,
        fenced_writes_match=fenced_writes_match,
    )


@pytest.mark.parametrize("fenced_writes_match", [True, False])
async def test_fencing_en_mark_cancelled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fenced_writes_match: bool
) -> None:
    """`_MARK_CANCELLED_SQL`, cancelación cooperativa tras adquirir (segundo
    punto de control)."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed, is_cancel_requested=[False, True])
    record_job_event_mock = AsyncMock()
    monkeypatch.setattr(store, "record_job_event", record_job_event_mock)
    job_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    job_dir.mkdir(parents=True)

    engine = _RecordingEngine(fenced_writes_match=fenced_writes_match)
    audio_source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    _assert_attempt_closed_only_when_still_ours(
        engine=engine,
        record_job_event_mock=record_job_event_mock,
        job_dir=job_dir,
        fenced_writes_match=fenced_writes_match,
    )


# ---------------------------------------------------------------------------
# QF1 (revisión/auditoría de 1efd94f): el escritor de progreso se cierra antes
# del estado terminal, sus errores no cambian el resultado del job y el último
# punto descartado por el límite se escribe al terminar la descarga.
# ---------------------------------------------------------------------------


def _worker_for_progress(tmp_path: Path, impl: Any) -> AcquisitionWorker:
    return AcquisitionWorker(
        engine=_RecordingEngine(),
        audio_source=_FakeAudioSource(impl=impl),
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )


async def test_el_escritor_de_progreso_se_cierra_antes_de_finish_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar el `close()` de `acquire_then_settle_progress` (queda
    sólo el del `finally` exterior, que corre tras `_finish_failure`).
    """
    _patch_claim_and_input(monkeypatch, _claimed())
    events: list[str] = []

    async def slow_write(engine: Any, payload: str) -> None:
        if json.loads(payload)["b"] != 1:
            return  # el aviso inicial de la fase no es el del tick
        await asyncio.sleep(0.05)
        events.append("write-done")

    monkeypatch.setattr(worker, "_send_progress_notification", slow_write)

    async def failing_acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=1, total=1000))
        raise AudioSourceError("boom", failure_class=FailureClass.VALIDATION)

    w = _worker_for_progress(tmp_path, failing_acquire)

    async def record_finish(*args: Any, **kwargs: Any) -> None:
        events.append("finish")

    monkeypatch.setattr(w, "_finish_failure", record_finish)

    await w.run_once()

    assert events == ["write-done", "finish"]


async def test_un_error_de_escritura_no_sql_no_cambia_un_resultado_exitoso(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar el `try/except Exception` de `LatestProgressWriter._drain`."""
    _patch_claim_and_input(monkeypatch, _claimed())

    async def broken_write(engine: Any, payload: str) -> None:
        raise RuntimeError("no es SQLAlchemyError")

    monkeypatch.setattr(worker, "_send_progress_notification", broken_write)

    async def ok_acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=1, total=1000))
        await asyncio.sleep(0.01)
        return AcquiredAudio(file_path=Path("/x"))

    w = _worker_for_progress(tmp_path, ok_acquire)
    finish_success = AsyncMock()
    finish_failure = AsyncMock()
    monkeypatch.setattr(w, "_finish_success", finish_success)
    monkeypatch.setattr(w, "_finish_failure", finish_failure)

    await w.run_once()

    finish_success.assert_awaited_once()
    finish_failure.assert_not_awaited()


async def test_close_no_relanza_un_error_de_escritura() -> None:
    async def broken(progress: AcquisitionProgress) -> None:
        raise RuntimeError("boom")

    writer = LatestProgressWriter(broken)
    writer.submit(_progress(downloaded=1, total=10))
    await writer.close()  # no debe lanzar


async def test_el_ultimo_punto_descartado_se_escribe_al_terminar_la_descarga(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar el `submit(throttle.last_dropped)` tras `acquire`."""
    _patch_claim_and_input(monkeypatch, _claimed())
    written: list[int | None] = []

    async def record_write(engine: Any, payload: str) -> None:
        written.append(json.loads(payload)["b"])

    monkeypatch.setattr(worker, "_send_progress_notification", record_write)

    async def acquire(request: Any, on_progress: Any) -> AcquiredAudio:
        on_progress(_progress(downloaded=0, total=1000))  # se escribe
        on_progress(_progress(downloaded=5, total=1000))  # 0,5 %: se descarta
        return AcquiredAudio(file_path=Path("/x"))

    w = _worker_for_progress(tmp_path, acquire)
    monkeypatch.setattr(w, "_finish_success", AsyncMock())

    await w.run_once()

    assert written[-1] == 5


def test_last_dropped_se_limpia_al_escribir_y_se_fija_al_descartar() -> None:
    clock = _FakeMonotonic()
    throttle = ProgressThrottle(min_interval_seconds=1.0, min_percent_step=5.0, monotonic=clock)
    first = _progress(downloaded=0, total=100)
    assert throttle.should_write(first) is True
    throttle.record_write(first)
    assert throttle.last_dropped is None
    second = _progress(downloaded=1, total=100)
    assert throttle.should_write(second) is False
    assert throttle.last_dropped is second
    clock.value = 2.0
    assert throttle.should_write(_progress(downloaded=2, total=100)) is True
    assert throttle.last_dropped is None


# ---------------------------------------------------------------------------
# F8 (revisión final M15, R2-M3 y R2-M4)
# ---------------------------------------------------------------------------


async def test_el_intento_anota_source_ref_con_el_video_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """R2-M3. Mutación: quitar `_record_source_ref` de `_run_attempt`."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine()
    audio_source = _FakeAudioSource(
        error=AudioSourceError("boom", failure_class=FailureClass.VALIDATION)
    )
    w = AcquisitionWorker(
        engine=engine, audio_source=audio_source, settings=_WORKER_SETTINGS, tmp_jobs_root=tmp_path
    )

    await w.run_once()

    writes = [
        params for sql, params in engine.connection.calls if "SET source_ref" in sql
    ]
    assert writes == [
        {"job_id": claimed.id, "attempt_no": claimed.attempt_no, "source_ref": "abc123"}
    ]


async def test_si_la_lease_se_pierde_se_cancela_la_adquisicion_y_no_se_cierra_nada(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """R2-M4. `melora_renew_lease` devuelve `False`: el intento en curso se
    cancela (no espera a `acquire_timeout_seconds`) y no hay cierre ni
    informe al planificador. Mutación: no cancelar `attempt_task` en
    `cancel_attempt_if_lease_lost`.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=False))
    engine = _RecordingEngine()
    acquire_cancelled = asyncio.Event()

    async def _acquire_forever(request: Any, on_progress: Any = None) -> AcquiredAudio:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            acquire_cancelled.set()
            raise
        raise AssertionError("no debía terminar sola")

    settings = WorkerSettings(heartbeat_interval_seconds=0.01, backoff=_BACKOFF)
    w = AcquisitionWorker(
        engine=engine,
        audio_source=_FakeAudioSource(impl=_acquire_forever),
        settings=settings,
        tmp_jobs_root=tmp_path,
    )

    await asyncio.wait_for(w.run_once(), timeout=5)

    assert acquire_cancelled.is_set()
    assert not engine.has_call("melora_scheduler_report")
    for terminal in ("state = 'available'", "state = 'failed'", "state = 'cancelled'", "state = 'queued'"):
        assert not engine.has_call(terminal)


async def test_el_temporal_es_por_intento_y_el_reaper_borra_solo_el_del_intento_vencido(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """R2-M4. La ruta es `<job_id>/<attempt_no>` y el reaper no toca el
    directorio de otro intento del mismo job. Mutación: devolver
    `tmp_jobs_root / str(job_id)` en `attempt_tmp_dir`, o purgar el
    directorio del job entero en el reaper.
    """
    job_id = uuid.uuid4()
    assert worker.attempt_tmp_dir(tmp_path, job_id, 7) == tmp_path / str(job_id) / "7"

    seen: list[Path] = []

    async def _record_destination(request: Any, on_progress: Any = None) -> AcquiredAudio:
        seen.append(request.destination_dir)
        raise AudioSourceError("boom", failure_class=FailureClass.VALIDATION)

    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    w = AcquisitionWorker(
        engine=_RecordingEngine(),
        audio_source=_FakeAudioSource(impl=_record_destination),
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
    )
    await w.run_once()
    assert seen == [tmp_path / str(claimed.id) / str(claimed.attempt_no)]

    expired_dir = worker.attempt_tmp_dir(tmp_path, job_id, 7)
    live_dir = worker.attempt_tmp_dir(tmp_path, job_id, 8)
    for directory in (expired_dir, live_dir):
        directory.mkdir(parents=True)
        (directory / "partial.webm").write_bytes(b"x")
    monkeypatch.setattr(store, "requeue_job_after_lease_expiry", AsyncMock())
    monkeypatch.setattr(store, "record_job_event", AsyncMock())
    reaper = AcquisitionWorker(
        engine=_RecordingEngine(
            expired_lease_rows=[
                SimpleNamespace(id=job_id, attempts=1, lease_recoveries=0, open_attempt_no=7)
            ]
        ),
        audio_source=_FakeAudioSource(),
        settings=_LEASE_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )

    assert await reaper._reap_one_expired_lease() is True

    assert not expired_dir.exists()
    assert (live_dir / "partial.webm").exists()
