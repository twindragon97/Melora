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


class FakeAudioSource:
    """Escribe un fichero distinto por llamada tras 5-200 ms y acaba siempre bien."""

    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> Any:
        from melora.acquisition.worker import AcquiredAudio

        await asyncio.sleep(random.uniform(*FAKE_DELAY_RANGE_SECONDS))
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(os.urandom(256))
        return AcquiredAudio(file_path=file_path)


async def _run_selector(
    selector_index: int, stop_event: Any, work_dir: Path, deadline: float
) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.acquisition.settings import WorkerSettings
    from melora.acquisition.worker import AcquisitionWorker
    from melora.platform.config import load_settings

    settings = load_settings()
    # Última defensa: este proceso nunca toca la base de producción.
    test_db_name = os.environ.get("MELORA_TEST_DB_NAME")
    if not test_db_name or settings.db_name != test_db_name or settings.db_name == "melora":
        raise SystemExit("selector: la base configurada no es la de pruebas")

    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    worker = AcquisitionWorker(
        engine=engine,
        audio_source=FakeAudioSource(),  # type: ignore[arg-type]
        settings=WorkerSettings(job_poll_interval_seconds=SELECTOR_POLL_SECONDS),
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
    selector_index: int, stop_event: Any, work_dir: Path, max_lifetime_seconds: float
) -> None:
    asyncio.run(
        _run_selector(
            selector_index, stop_event, work_dir, time.monotonic() + max_lifetime_seconds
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
