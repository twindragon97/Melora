"""Refresco periódico de las métricas que no salen de las peticiones HTTP.

El puerto de métricas no tiene autenticación, así que un raspado nunca consulta la base: una tarea
del propio `api` lee las fuentes cada `METRICS_REFRESH_SECONDS` y deja los valores en los gauges, y
el hilo de raspado sólo lee lo guardado. Si una lectura falla se registra un aviso con el tipo de
la excepción (nunca su mensaje) y el gauge conserva su último valor.

No hay métrica del latido del worker: el worker no persiste ninguno (el de mantenimiento es sólo
una línea de log y el de las descargas renueva la `lease_expires_at` de cada job mientras descarga).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.models import JobState
from melora.observability.metrics import ApiMetrics

logger = logging.getLogger(__name__)

METRICS_REFRESH_SECONDS = 15.0
# Menor que el intervalo: una lectura de base o disco que no contesta cuenta como fallo de esa fuente.
READ_TIMEOUT_SECONDS = 10.0
# Escanear las copias recorre el disco y registra un aviso por cada directorio descartado, así que
# se hace mucho menos a menudo que el resto.
BACKUP_REFRESH_SECONDS = 600.0

_COUNT_JOBS_BY_STATE_SQL = text("SELECT state, count(*) AS total FROM acquisition_job GROUP BY state")


def build_download_job_counter(engine: AsyncEngine) -> Callable[[], Awaitable[Mapping[str, int]]]:
    """Lector de `acquisition_job` con el rol de la aplicación (tiene `SELECT` sobre la tabla)."""

    async def count_jobs_by_state() -> Mapping[str, int]:
        async with engine.connect() as connection:
            rows = (await connection.execute(_COUNT_JOBS_BY_STATE_SQL)).all()
            await connection.rollback()
        return {row.state: int(row.total) for row in rows}

    return count_jobs_by_state


@dataclass(frozen=True)
class MetricsSources:
    """De dónde sale cada valor. Los dos primeros tocan la base o el disco; los otros, sólo memoria."""

    download_job_counts: Callable[[], Awaitable[Mapping[str, int]]]
    last_good_backup_at: Callable[[], Awaitable[datetime | None]]
    sse_connections: Callable[[], int]
    db_pool_in_use: Callable[[], int]


class MetricsRefresher:
    """La tarea que mantiene al día los gauges; existe sólo si hay puerto de métricas."""

    def __init__(
        self,
        metrics: ApiMetrics,
        sources: MetricsSources,
        *,
        interval_seconds: float = METRICS_REFRESH_SECONDS,
        read_timeout_seconds: float = READ_TIMEOUT_SECONDS,
        backup_interval_seconds: float = BACKUP_REFRESH_SECONDS,
    ) -> None:
        self._metrics = metrics
        self._sources = sources
        self._interval_seconds = interval_seconds
        self._read_timeout_seconds = read_timeout_seconds
        self._backup_interval_seconds = backup_interval_seconds
        self._last_backup_read: float | None = None
        self._failing: dict[str, str] = {}
        self._task: asyncio.Task[None] | None = None
        # La lectura de copias corre en un hilo que un plazo vencido no puede interrumpir: se guarda
        # para no lanzar otra mientras la anterior siga esperando al disco.
        self._backup_task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="metrics-refresh")

    async def stop(self) -> None:
        task, self._task = self._task, None
        backup_task, self._backup_task = self._backup_task, None
        if backup_task is not None:
            backup_task.cancel()
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _run(self) -> None:
        while True:
            await self.refresh_once()
            await asyncio.sleep(self._interval_seconds)

    async def refresh_once(self) -> None:
        # Primero lo que vive en memoria: una base o un disco colgados no deben dejarlo sin actualizar.
        results = [
            await self._read("streams SSE", self._refresh_sse),
            await self._read("pool de la base", self._refresh_pool),
            await self._read("jobs de descarga", self._refresh_download_jobs, timeout=self._read_timeout_seconds),
        ]
        if self._backup_is_due():
            results.append(
                await self._read(
                    "última copia de seguridad", self._refresh_backup, timeout=self._read_timeout_seconds
                )
            )
        # Una fuente que falló y aún no se ha vuelto a leer (las copias) sigue contando como fallo.
        if all(results) and not self._failing:
            self._metrics.refresh_success_timestamp.set(datetime.now(UTC).timestamp())

    def _backup_is_due(self) -> bool:
        now = time.monotonic()
        if self._last_backup_read is not None and now - self._last_backup_read < self._backup_interval_seconds:
            return False
        self._last_backup_read = now
        return True

    async def _read(
        self, what: str, refresh: Callable[[], Awaitable[None]], *, timeout: float | None = None
    ) -> bool:
        try:
            await asyncio.wait_for(refresh(), timeout)
        except Exception as exc:  # noqa: BLE001 - una lectura rota no tumba la tarea ni las demás
            error_type = type(exc).__name__
            # Una fuente que falla siempre avisaría cada pasada: sólo se avisa al cambiar el estado.
            if self._failing.get(what) != error_type:
                logger.warning("No se pudo refrescar la métrica de %s (%s)", what, error_type)
            self._failing[what] = error_type
            return False
        if self._failing.pop(what, None) is not None:
            logger.info("La métrica de %s vuelve a refrescarse", what)
        return True

    async def _refresh_download_jobs(self) -> None:
        counts = await self._sources.download_job_counts()
        for state in JobState:
            self._metrics.download_jobs.labels(state=state.value).set(counts.get(state.value, 0))

    async def _refresh_backup(self) -> None:
        previous = self._backup_task
        if previous is not None:
            if not previous.done():
                raise TimeoutError("la lectura anterior de copias sigue sin terminar")
            self._backup_task = None
            # Recoger la excepción de una lectura que acabó fuera de plazo evita el aviso de «nunca recuperada».
            if not previous.cancelled():
                previous.exception()
        self._backup_task = asyncio.create_task(self._read_last_backup(), name="metrics-backup-read")
        # El escudo deja que el plazo corte la espera sin cancelar la lectura, cuyo hilo no se puede abortar.
        await asyncio.shield(self._backup_task)

    async def _read_last_backup(self) -> None:
        last = await self._sources.last_good_backup_at()
        self._metrics.backup_last_success_timestamp.set(0 if last is None else last.timestamp())

    async def _refresh_sse(self) -> None:
        self._metrics.sse_connections.set(self._sources.sse_connections())

    async def _refresh_pool(self) -> None:
        self._metrics.db_pool_in_use.set(self._sources.db_pool_in_use())
