"""Refresco de las métricas que no salen de HTTP: valores, fallos, ciclo de vida y estados completos."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime

import pytest
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from melora.acquisition.models import JobState
from melora.observability.metrics import ApiMetrics
from melora.observability.refresh import MetricsRefresher, MetricsSources

_BACKUP_AT = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)


class _Sources:
    def __init__(self) -> None:
        self.counts: Mapping[str, int] = {"queued": 3, "downloading": 1}
        self.backup_at: datetime | None = _BACKUP_AT
        self.sse = 4
        self.pool = 2
        self.database_down = False

    async def download_job_counts(self) -> Mapping[str, int]:
        if self.database_down:
            raise ConnectionError("password=secreta host=interno")
        return self.counts

    async def last_good_backup_at(self) -> datetime | None:
        if self.database_down:
            raise ConnectionError("password=secreta host=interno")
        return self.backup_at

    def as_sources(self) -> MetricsSources:
        return MetricsSources(
            download_job_counts=self.download_job_counts,
            last_good_backup_at=self.last_good_backup_at,
            sse_connections=lambda: self.sse,
            db_pool_in_use=lambda: self.pool,
        )


def _values(metrics: ApiMetrics) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    return {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in text_string_to_metric_families(generate_latest(metrics.registry).decode())
        for sample in family.samples
    }


def _job_gauge(metrics: ApiMetrics, state: str) -> float:
    return _values(metrics)[("melora_download_jobs", (("state", state),))]


def _plain(metrics: ApiMetrics, name: str) -> float:
    return _values(metrics)[(name, ())]


def test_antes_del_primer_refresco_estan_todos_los_estados_a_cero() -> None:
    metrics = ApiMetrics(version="t")

    for state in JobState:
        assert _job_gauge(metrics, state.value) == 0
    states = {dict(labels)["state"] for name, labels in _values(metrics) if name == "melora_download_jobs"}
    assert states == {state.value for state in JobState}


def test_el_refresco_pone_los_valores_y_los_estados_ausentes_siguen_a_cero() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()

    asyncio.run(MetricsRefresher(metrics, sources.as_sources()).refresh_once())

    assert _job_gauge(metrics, "queued") == 3
    assert _job_gauge(metrics, "downloading") == 1
    assert _job_gauge(metrics, "failed") == 0
    assert _plain(metrics, "melora_backup_last_success_timestamp_seconds") == _BACKUP_AT.timestamp()
    assert _plain(metrics, "melora_sse_connections") == 4
    assert _plain(metrics, "melora_db_pool_in_use") == 2
    assert _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds") > 0


def test_un_estado_que_desaparece_de_la_base_vuelve_a_cero() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    refresher = MetricsRefresher(metrics, sources.as_sources())
    asyncio.run(refresher.refresh_once())

    sources.counts = {}
    asyncio.run(refresher.refresh_once())

    assert _job_gauge(metrics, "queued") == 0


def test_sin_copia_buena_el_instante_es_cero() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    sources.backup_at = None

    asyncio.run(MetricsRefresher(metrics, sources.as_sources()).refresh_once())

    assert _plain(metrics, "melora_backup_last_success_timestamp_seconds") == 0


def test_si_las_copias_buenas_desaparecen_el_instante_vuelve_a_cero() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    refresher = MetricsRefresher(metrics, sources.as_sources(), backup_interval_seconds=0)
    asyncio.run(refresher.refresh_once())
    assert _plain(metrics, "melora_backup_last_success_timestamp_seconds") == _BACKUP_AT.timestamp()

    sources.backup_at = None
    asyncio.run(refresher.refresh_once())

    assert _plain(metrics, "melora_backup_last_success_timestamp_seconds") == 0


def test_las_copias_no_se_escanean_en_cada_pasada() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    calls = 0

    async def counting_backup() -> datetime | None:
        nonlocal calls
        calls += 1
        return _BACKUP_AT

    refresher = MetricsRefresher(
        metrics,
        MetricsSources(
            download_job_counts=sources.download_job_counts,
            last_good_backup_at=counting_backup,
            sse_connections=lambda: 0,
            db_pool_in_use=lambda: 0,
        ),
        backup_interval_seconds=3600,
    )
    for _ in range(3):
        asyncio.run(refresher.refresh_once())

    assert calls == 1
    assert _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds") > 0


def test_una_copia_que_fallo_sigue_contando_como_fallo_en_las_pasadas_que_no_la_leen() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()

    async def broken_backup() -> datetime | None:
        raise OSError("disco")

    refresher = MetricsRefresher(
        metrics,
        MetricsSources(
            download_job_counts=sources.download_job_counts,
            last_good_backup_at=broken_backup,
            sse_connections=lambda: 0,
            db_pool_in_use=lambda: 0,
        ),
        backup_interval_seconds=3600,
    )
    for _ in range(3):
        asyncio.run(refresher.refresh_once())

    assert _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds") == 0


def test_un_fallo_repetido_avisa_una_vez_y_al_recuperarse_informa(
    caplog: pytest.LogCaptureFixture,
) -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    refresher = MetricsRefresher(metrics, sources.as_sources(), backup_interval_seconds=0)
    sources.database_down = True
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            asyncio.run(refresher.refresh_once())
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 2  # una por fuente rota (jobs y copias), no una por pasada
        sources.database_down = False
        asyncio.run(refresher.refresh_once())

    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2
    assert len([r for r in caplog.records if r.levelno == logging.INFO]) == 2


def test_una_lectura_de_base_colgada_no_impide_actualizar_sse_y_pool() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()

    async def hanging_jobs() -> Mapping[str, int]:
        await asyncio.sleep(3600)
        return {}

    refresher = MetricsRefresher(
        metrics,
        MetricsSources(
            download_job_counts=hanging_jobs,
            last_good_backup_at=sources.last_good_backup_at,
            sse_connections=lambda: 7,
            db_pool_in_use=lambda: 5,
        ),
        read_timeout_seconds=0.05,
    )

    asyncio.run(asyncio.wait_for(refresher.refresh_once(), 2))

    assert _plain(metrics, "melora_sse_connections") == 7
    assert _plain(metrics, "melora_db_pool_in_use") == 5
    assert _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds") == 0


def _sources_with_backup(sources: _Sources, backup: Callable[[], Awaitable[datetime | None]]) -> MetricsSources:
    return MetricsSources(
        download_job_counts=sources.download_job_counts,
        last_good_backup_at=backup,
        sse_connections=lambda: 0,
        db_pool_in_use=lambda: 0,
    )


async def _wait_until(condition: Callable[[], bool], *, seconds: float = 3) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert condition()


def test_un_disco_colgado_no_acumula_hilos_y_al_volver_se_lanza_otra_lectura(
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = threading.Event()
    calls = 0
    returned = 0

    def wait_for_release() -> None:
        nonlocal returned
        release.wait()
        returned += 1

    async def blocking_backup() -> datetime | None:
        nonlocal calls
        calls += 1
        await asyncio.to_thread(wait_for_release)
        return _BACKUP_AT

    async def scenario() -> tuple[int, int, float]:
        baseline = threading.active_count()
        metrics = ApiMetrics(version="t")
        refresher = MetricsRefresher(
            metrics,
            _sources_with_backup(_Sources(), blocking_backup),
            read_timeout_seconds=0.05,
            backup_interval_seconds=0,
        )
        try:
            for _ in range(6):
                await asyncio.wait_for(refresher.refresh_once(), 2)
            extra_threads = threading.active_count() - baseline
            calls_while_hung = calls
            success = _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds")
            release.set()
            await _wait_until(lambda: returned == calls)
            await asyncio.wait_for(refresher.refresh_once(), 2)
            return extra_threads, calls_while_hung, success
        finally:
            release.set()
            await refresher.stop()
            await _wait_until(lambda: returned == calls)

    with caplog.at_level(logging.WARNING):
        extra_threads, calls_while_hung, success = asyncio.run(scenario())

    assert extra_threads <= 1
    assert calls_while_hung == 1
    assert calls == 2
    assert success == 0
    # Un aviso por el estado de fallo, no uno por pasada.
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_una_lectura_de_copias_colgada_cuenta_como_fallo_dentro_del_plazo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = threading.Event()

    async def blocking_backup() -> datetime | None:
        await asyncio.to_thread(release.wait)
        return None

    async def scenario() -> float:
        metrics = ApiMetrics(version="t")
        refresher = MetricsRefresher(
            metrics, _sources_with_backup(_Sources(), blocking_backup), read_timeout_seconds=0.05
        )
        try:
            await asyncio.wait_for(refresher.refresh_once(), 1)
            return _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds")
        finally:
            release.set()
            await refresher.stop()

    with caplog.at_level(logging.WARNING):
        success = asyncio.run(scenario())

    assert success == 0
    assert "TimeoutError" in caplog.text


def test_sse_y_pool_se_actualizan_antes_de_que_la_lectura_de_jobs_agote_su_plazo() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()

    async def hanging_jobs() -> Mapping[str, int]:
        await asyncio.sleep(3600)
        return {}

    refresher = MetricsRefresher(
        metrics,
        MetricsSources(
            download_job_counts=hanging_jobs,
            last_good_backup_at=sources.last_good_backup_at,
            sse_connections=lambda: 7,
            db_pool_in_use=lambda: 5,
        ),
        read_timeout_seconds=3600,
    )

    async def scenario() -> None:
        running = asyncio.create_task(refresher.refresh_once())
        try:
            await asyncio.sleep(0.1)
            assert not running.done()
            assert _plain(metrics, "melora_sse_connections") == 7
            assert _plain(metrics, "melora_db_pool_in_use") == 5
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)

    asyncio.run(scenario())


def test_si_la_base_falla_se_conservan_los_valores_y_se_avisa_sin_volcar_el_mensaje(
    caplog: pytest.LogCaptureFixture,
) -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()
    refresher = MetricsRefresher(metrics, sources.as_sources())
    asyncio.run(refresher.refresh_once())
    succeeded_at = _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds")

    sources.database_down = True
    sources.sse = 9
    with caplog.at_level(logging.WARNING):
        asyncio.run(refresher.refresh_once())

    assert _job_gauge(metrics, "queued") == 3
    assert _plain(metrics, "melora_backup_last_success_timestamp_seconds") == _BACKUP_AT.timestamp()
    # Las lecturas en memoria no dependen de la base y siguen al día.
    assert _plain(metrics, "melora_sse_connections") == 9
    # No hubo un refresco limpio: la marca de éxito no avanza.
    assert _plain(metrics, "melora_metrics_refresh_success_timestamp_seconds") == succeeded_at
    assert "ConnectionError" in caplog.text
    assert "secreta" not in caplog.text
    assert "interno" not in caplog.text


async def _stop_within(refresher: MetricsRefresher, *, seconds: float) -> None:
    """Para el refresco sin cancelar la espera: `wait_for` taparía una parada que no cancela la tarea."""
    stopping = asyncio.create_task(refresher.stop())
    done, _ = await asyncio.wait({stopping}, timeout=seconds)
    if not done:
        stopping.cancel()
    assert done, "parar el refresco no terminó: la tarea no se canceló"
    await stopping


async def _idle_loop_with_refresher(metrics: ApiMetrics, sources: _Sources) -> list[str]:
    refresher = MetricsRefresher(metrics, sources.as_sources(), interval_seconds=0.01)
    refresher.start()
    await asyncio.sleep(0.05)
    await _stop_within(refresher, seconds=1)
    await asyncio.sleep(0)
    return [task.get_name() for task in asyncio.all_tasks() if task is not asyncio.current_task()]


def test_la_tarea_refresca_sola_y_al_pararla_no_deja_ninguna_viva() -> None:
    metrics = ApiMetrics(version="t")
    sources = _Sources()

    remaining = asyncio.run(_idle_loop_with_refresher(metrics, sources))

    assert _job_gauge(metrics, "queued") == 3
    assert "metrics-refresh" not in remaining


def test_parar_dos_veces_o_sin_arrancar_no_falla() -> None:
    async def scenario() -> None:
        refresher = MetricsRefresher(ApiMetrics(version="t"), _Sources().as_sources())
        await refresher.stop()
        refresher.start()
        await _stop_within(refresher, seconds=1)
        await _stop_within(refresher, seconds=1)

    asyncio.run(scenario())


def test_sin_puerto_de_metricas_la_app_no_crea_el_refresco() -> None:
    from melora.interfaces.http.app import create_app

    assert create_app().state.metrics_refresher is None
    assert isinstance(create_app(metrics=ApiMetrics(version="t")).state.metrics_refresher, MetricsRefresher)


def test_la_fuente_del_pool_lee_los_enganchados_del_motor() -> None:
    from types import SimpleNamespace

    from melora.interfaces.http.app import build_metrics_sources

    engine = SimpleNamespace(sync_engine=SimpleNamespace(pool=SimpleNamespace(checkedout=lambda: 6)))
    metrics = ApiMetrics(version="t")
    sources = build_metrics_sources(engine, "unused", sse_connections=lambda: 0)  # type: ignore[arg-type]

    asyncio.run(MetricsRefresher(metrics, sources).refresh_once())

    assert _plain(metrics, "melora_db_pool_in_use") == 6


def test_las_fuentes_en_memoria_de_la_app_leen_el_registro_de_streams_y_el_pool() -> None:
    import uuid

    from melora.interfaces.http.app import create_app

    app = create_app(metrics=ApiMetrics(version="t"))
    sources = app.state.metrics_refresher._sources
    assert sources.sse_connections() == 0
    assert sources.db_pool_in_use() == 0

    ticket = app.state.stream_registry.admit(uuid.uuid4(), uuid.uuid4())

    assert sources.sse_connections() == 1
    ticket.release()
    assert sources.sse_connections() == 0
