"""El proceso hijo de la fixture: un selector real del planificador.

Vive en un módulo propio, importable, porque `multiprocessing` en modo `spawn` no
hereda nada del proceso de pytest: reimporta este módulo y llama a `selector_main`.
Ejecuta el camino de producción (`AcquisitionWorker.run_forever`, que reclama con
`melora_claim_jobs`) con un proveedor de audio falso que tarda 5-200 ms.

Dos salvaguardas contra el huérfano, además del Job Object y el `daemon=True` del
padre (`.claude/rules/background-tasks.md`): el hijo sale cuando el padre activa
`stop_event`, y sale solo pasado `max_lifetime_seconds` aunque nadie se lo pida.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import random
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

FAKE_DELAY_RANGE_SECONDS = (0.005, 0.200)
SELECTOR_POLL_SECONDS = 0.05

_FFPROBE_METADATA_JSON = json.dumps(
    {
        "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
        "format": {
            "format_name": "matroska,webm",
            "duration": "149.181000",
            "size": "2332762",
            "bit_rate": "125097",
        },
    }
)


async def _fake_ffprobe_runner(argv: Sequence[str]) -> tuple[int, bytes, bytes]:
    if "json" in argv:
        return 0, _FFPROBE_METADATA_JSON.encode("utf-8"), b""
    if "v" in argv:
        return 0, b"", b""
    if "a" in argv:
        return 0, b"0\n", b""
    raise AssertionError(f"ffprobe invocado con un argv inesperado: {argv}")


@dataclasses.dataclass(frozen=True)
class VideoBehaviour:
    """Qué hace el proveedor falso con un vídeo (clave: `video_id`).

    `delay_seconds` fija la duración; `None` es el azar de 5-200 ms. `failure_class` es
    el valor de `FailureClass` con el que falla **cada** intento (p. ej. `rate_limited`,
    que el worker traduce a la señal `rate_limited` por `_scheduler_outcome_for`); `None`
    acaba bien. Es un dato plano para que viaje al hijo `spawn` por argumentos.
    """

    delay_seconds: float | None = None
    failure_class: str | None = None


@dataclasses.dataclass(frozen=True)
class SelectorConfig:
    """Lo que el caso decide del proveedor falso y del worker de un selector."""

    behaviours: dict[str, VideoBehaviour] = dataclasses.field(default_factory=dict)
    #: Si no es `None`, el backoff de reintento del worker es éste, fijo y sin jitter ni
    #: suelo de `rate_limited`: así un job que falló vuelve a ser reclamable enseguida.
    fast_retry_seconds: float | None = None
    #: Un `Event` de `multiprocessing`: mientras no esté activado, `acquire()` espera antes
    #: de empezar su duración. Permite que el caso fije cuándo "arranca" lo que ya está
    #: en vuelo, sin depender de lo que tarde en levantarse cada proceso `spawn`.
    start_gate: Any = None


class FakeAudioSource:
    """Un fichero distinto por llamada; duración y fallo según `VideoBehaviour`."""

    def __init__(
        self, behaviours: dict[str, VideoBehaviour] | None = None, start_gate: Any = None
    ) -> None:
        self._behaviours = behaviours or {}
        self._start_gate = start_gate

    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> Any:
        from melora.acquisition.models import FailureClass
        from melora.acquisition.worker import AcquiredAudio
        from melora.providers.audio_source import AudioSourceError

        behaviour = self._behaviours.get(request.video_id, VideoBehaviour())
        while self._start_gate is not None and not self._start_gate.is_set():
            await asyncio.sleep(0.01)
        await asyncio.sleep(
            behaviour.delay_seconds
            if behaviour.delay_seconds is not None
            else random.uniform(*FAKE_DELAY_RANGE_SECONDS)
        )
        if behaviour.failure_class is not None:
            raise AudioSourceError(
                "fallo pedido por el caso", failure_class=FailureClass(behaviour.failure_class)
            )
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(os.urandom(256))
        return AcquiredAudio(file_path=file_path)


async def _run_selector(
    selector_index: int,
    stop_event: Any,
    work_dir: Path,
    deadline: float,
    config: SelectorConfig,
) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.acquisition.settings import WorkerBackoffSettings, WorkerSettings
    from melora.acquisition.worker import AcquisitionWorker
    from melora.platform.config import load_settings

    settings = load_settings()
    # Última defensa: este proceso nunca toca la base de producción.
    test_db_name = os.environ.get("MELORA_TEST_DB_NAME")
    if not test_db_name or settings.db_name != test_db_name or settings.db_name == "melora":
        raise SystemExit("selector: la base configurada no es la de pruebas")

    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    worker_settings = WorkerSettings(job_poll_interval_seconds=SELECTOR_POLL_SECONDS)
    if config.fast_retry_seconds is not None:
        worker_settings = dataclasses.replace(
            worker_settings,
            backoff=WorkerBackoffSettings(
                base_seconds=config.fast_retry_seconds,
                cap_seconds=config.fast_retry_seconds,
                jitter_fraction=0.0,
                rate_limited_floor_seconds=0.0,
            ),
        )
    worker = AcquisitionWorker(
        engine=engine,
        audio_source=FakeAudioSource(config.behaviours, config.start_gate),  # type: ignore[arg-type]
        settings=worker_settings,
        tmp_jobs_root=work_dir / "jobs",
        worker_id=f"cc-selector-{selector_index}-{os.getpid()}",
        run_ffprobe=_fake_ffprobe_runner,
        media_root=work_dir / "media",
    )
    asyncio_stop = asyncio.Event()

    async def watch_parent() -> None:
        while not stop_event.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        asyncio_stop.set()

    watcher = asyncio.create_task(watch_parent())
    try:
        await worker.run_forever(asyncio_stop)
    finally:
        watcher.cancel()
        await engine.dispose()


def selector_main(
    selector_index: int,
    stop_event: Any,
    work_dir: Path,
    max_lifetime_seconds: float,
    config: SelectorConfig | None = None,
) -> None:
    asyncio.run(
        _run_selector(
            selector_index,
            stop_event,
            work_dir,
            time.monotonic() + max_lifetime_seconds,
            config or SelectorConfig(),
        )
    )


# ---------------------------------------------------------------------------
# Selector trampa (G-b, I6 con muerte a mitad)
# ---------------------------------------------------------------------------


async def _run_trap(
    claimed_count: Any, backend_pid: Any, ready_event: Any, deadline: float
) -> None:
    """Reclama con `melora_claim_jobs` y se queda con la transacción abierta y ociosa.

    Nunca hace commit: o lo mata el padre (`Process.kill()`) o sale solo al vencer
    `deadline`, y entonces la transacción se deshace al cerrar la conexión.
    """
    from datetime import timedelta

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.config import load_settings

    settings = load_settings()
    test_db_name = os.environ.get("MELORA_TEST_DB_NAME")
    if not test_db_name or settings.db_name != test_db_name or settings.db_name == "melora":
        raise SystemExit("trampa: la base configurada no es la de pruebas")

    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text("SELECT job_id FROM melora_claim_jobs(:worker_id, 1, :lease_ttl)"),
                    {"worker_id": f"cc-trap-{os.getpid()}", "lease_ttl": timedelta(minutes=2)},
                )
            ).all()
            backend_pid.value = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar()
            claimed_count.value = sum(1 for row in rows if row.job_id is not None)
            ready_event.set()
            while time.monotonic() < deadline:
                await asyncio.sleep(0.05)
    finally:
        await engine.dispose()


def trap_main(
    claimed_count: Any,
    backend_pid: Any,
    ready_event: Any,
    max_lifetime_seconds: float,
) -> None:
    asyncio.run(
        _run_trap(
            claimed_count, backend_pid, ready_event, time.monotonic() + max_lifetime_seconds
        )
    )
