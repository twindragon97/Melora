"""M27 F5: ciclo de vida de `image_cpu`, apagado y retraso de desarrollo (R-L4, R-L5, R-L6, R-L8)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from melora.interfaces.http.app import _close_services_on_shutdown
from melora.media.artwork_ingest import LEASE_SECONDS
from melora.media.image_fetch import COVER_DEADLINE_SECONDS
from melora.media.derivatives import ArtworkDerivatives
from melora.media.image_cpu import ImageCpu
from melora.platform.config import (
    ARTWORK_DEV_FETCH_DELAY_MS_ENV,
    load_artwork_dev_fetch_delay_seconds,
)

_THREADS = 2


class _ThreadProbe:
    """Cuenta cuántas operaciones están dentro del hilo a la vez."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.current = 0
        self.peak = 0
        self.started = threading.Semaphore(0)
        self.release = threading.Event()

    def work(self) -> None:
        with self._lock:
            self.current += 1
            self.peak = max(self.peak, self.current)
        self.started.release()
        self.release.wait(timeout=10)
        with self._lock:
            self.current -= 1


async def _wait_started(probe: _ThreadProbe, count: int) -> None:
    for _ in range(count):
        assert await asyncio.to_thread(probe.started.acquire, True, 5)


async def test_cancelar_al_que_espera_no_libera_el_cupo_hasta_que_acaba_el_hilo() -> None:
    cpu = ImageCpu(_THREADS)
    probe = _ThreadProbe()
    first = [asyncio.create_task(cpu.run(probe.work)) for _ in range(_THREADS)]
    await _wait_started(probe, _THREADS)
    for task in first:
        task.cancel()
    await asyncio.gather(*first, return_exceptions=True)

    extra = [asyncio.create_task(cpu.run(probe.work)) for _ in range(_THREADS)]
    await asyncio.sleep(0.2)
    assert probe.peak == _THREADS
    assert probe.current == _THREADS

    probe.release.set()
    await asyncio.gather(*extra)
    assert probe.peak == _THREADS


async def test_run_within_tampoco_libera_el_cupo_al_cancelar() -> None:
    cpu = ImageCpu(1)
    probe = _ThreadProbe()
    first = asyncio.create_task(cpu.run_within(1.0, probe.work))
    await _wait_started(probe, 1)
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)

    second = asyncio.create_task(cpu.run_within(5.0, probe.work))
    await asyncio.sleep(0.2)
    assert probe.current == 1
    probe.release.set()
    await second
    assert probe.peak == 1


class _Closable:
    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.closed = False
        self.started = False

    def start(self) -> None:
        self.started = True

    async def aclose(self) -> None:
        self.closed = True
        if self.fails:
            raise RuntimeError("boom")


async def test_si_el_primer_cierre_falla_los_demas_se_cierran() -> None:
    app = FastAPI()
    thumbnails = _Closable(fails=True)
    fetcher = _Closable()
    images = _Closable()
    derivatives = _Closable()
    app.state.thumbnail_ingest = thumbnails
    app.state.artwork_fetcher = fetcher
    app.state.image_fetcher = images
    app.state.artwork_derivatives = derivatives

    async with _close_services_on_shutdown(app):
        pass

    assert [thumbnails.closed, fetcher.closed, images.closed, derivatives.closed] == [True] * 4


async def test_si_falla_un_cierre_intermedio_siguen_los_posteriores() -> None:
    app = FastAPI()
    fetcher = _Closable(fails=True)
    images = _Closable()
    derivatives = _Closable()
    app.state.artwork_fetcher = fetcher
    app.state.image_fetcher = images
    app.state.artwork_derivatives = derivatives

    async with _close_services_on_shutdown(app):
        pass

    assert images.closed
    assert derivatives.closed


@pytest.mark.parametrize("configured_ms", ["60000", "1000000"])
def test_el_retraso_de_desarrollo_nunca_alcanza_el_lease(
    monkeypatch: pytest.MonkeyPatch, configured_ms: str
) -> None:
    monkeypatch.setenv(ARTWORK_DEV_FETCH_DELAY_MS_ENV, configured_ms)

    delay = load_artwork_dev_fetch_delay_seconds(is_development=True)

    assert delay > 0
    assert delay + COVER_DEADLINE_SECONDS < LEASE_SECONDS


async def test_aclose_de_derivados_cancela_y_espera_lo_que_esta_en_vuelo(tmp_path: Path) -> None:
    derivatives = ArtworkDerivatives(
        artwork_root=tmp_path / "artwork",
        image_cpu=SimpleNamespace(),  # type: ignore[arg-type]
        limits=SimpleNamespace(),  # type: ignore[arg-type]
        storage_usage=None,  # type: ignore[arg-type]
        make_room=None,  # type: ignore[arg-type]
    )
    never = asyncio.Event()

    async def hang() -> bytes:
        await never.wait()
        return b""

    task = asyncio.get_running_loop().create_task(hang())
    derivatives._in_flight[("hash", "profile")] = task  # noqa: SLF001
    await asyncio.sleep(0)

    await derivatives.aclose()

    assert task.cancelled()
