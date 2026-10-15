"""El cupo de clics de `get_song_details` (M7 S7, ADR-0020 §6.1).

Sin red. El cliente es un doble cuyo `get_song` se bloquea en un
`threading.Event`, que es lo que hace un proveedor colgado. Para no esperar 5 s
reales las pruebas inyectan `click_timeout_s` reducido (0.2 s); la constante
real, 5.0, se comprueba aparte.

Cada prueba libera el `Event` y cierra el proveedor al terminar, así que no
quedan hilos colgados.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from melora.providers import youtube_music
from melora.providers.errors import UpstreamUnavailable
from melora.providers.youtube_music import YouTubeMusicCatalogProvider

pytestmark = pytest.mark.asyncio

_VIDEO = "iKLU7z_xdYQ"
_CLICK_TIMEOUT_S = 0.2


class _HangingClient:
    """`get_song` se queda esperando al `Event`; `search` contesta al instante."""

    def __init__(self) -> None:
        self.release_threads = threading.Event()
        self._lock = threading.Lock()
        self.busy = 0
        self.max_busy = 0
        self.song_calls = 0

    def get_song(self, video_id: str) -> Any:
        with self._lock:
            self.song_calls += 1
            self.busy += 1
            self.max_busy = max(self.max_busy, self.busy)
        try:
            self.release_threads.wait(timeout=30)
        finally:
            with self._lock:
                self.busy -= 1
        return {}

    def search(self, query: str, *, filter: str, limit: int) -> Any:  # noqa: A002
        return []


class _CountingSemaphore(asyncio.Semaphore):
    def __init__(self, value: int) -> None:
        super().__init__(value)
        self.releases = 0
        self.release_threads: list[int] = []

    def release(self) -> None:
        self.releases += 1
        self.release_threads.append(threading.get_ident())
        super().release()


class _FailingAcquireSemaphore(_CountingSemaphore):
    async def acquire(self) -> bool:
        raise RuntimeError("fallo al adquirir")


def _instrument(provider: YouTubeMusicCatalogProvider) -> tuple[Any, Any]:
    general = _CountingSemaphore(4)
    click = _CountingSemaphore(1)
    provider._slots = general  # noqa: SLF001
    provider._click_slots = click  # noqa: SLF001
    return general, click


async def _until(condition: Any, *, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "la condición no llegó a cumplirse"
        await asyncio.sleep(0.01)


@pytest.fixture
async def hanging() -> AsyncIterator[tuple[YouTubeMusicCatalogProvider, _HangingClient]]:
    client = _HangingClient()
    provider = YouTubeMusicCatalogProvider(client, click_timeout_s=_CLICK_TIMEOUT_S)
    try:
        yield provider, client
    finally:
        client.release_threads.set()
        await _until(lambda: client.busy == 0)
        await provider.aclose()


async def test_el_timeout_del_clic_por_defecto_es_de_5_segundos() -> None:
    assert youtube_music._DEFAULT_CLICK_TIMEOUT_S == 5.0  # noqa: SLF001
    assert youtube_music._CLICK_SLOTS == 1  # noqa: SLF001


async def test_el_permiso_vuelve_cuando_termina_el_hilo_y_una_sola_vez(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    provider, client = hanging
    general, click = _instrument(provider)

    with pytest.raises(UpstreamUnavailable):
        await provider.get_song_details(_VIDEO)

    # El timeout ya venció, pero el hilo sigue colgado: nada se ha soltado.
    assert client.busy == 1
    assert (general.releases, click.releases) == (0, 0)

    client.release_threads.set()
    await _until(lambda: general.releases >= 1 and click.releases >= 1)
    await asyncio.sleep(0.1)  # una liberación duplicada tendría tiempo de verse
    assert (general.releases, click.releases) == (1, 1)


async def test_los_permisos_se_sueltan_desde_el_hilo_del_bucle_no_desde_el_del_worker(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    """`Semaphore.release` no es seguro desde otro hilo: va por `call_soon_threadsafe`."""
    provider, client = hanging
    general, click = _instrument(provider)
    with pytest.raises(UpstreamUnavailable):
        await provider.get_song_details(_VIDEO)

    client.release_threads.set()
    await _until(lambda: general.releases >= 1 and click.releases >= 1)

    assert general.release_threads == [threading.get_ident()]
    assert click.release_threads == [threading.get_ident()]


async def test_clics_sucesivos_con_el_proveedor_colgado_no_ocupan_mas_de_un_hilo(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    provider, client = hanging

    for _ in range(4):
        started = time.monotonic()
        with pytest.raises(UpstreamUnavailable):
            await provider.get_song_details(_VIDEO)
        assert time.monotonic() - started < _CLICK_TIMEOUT_S + 1.0

    assert client.song_calls == 1
    assert client.max_busy == 1


async def test_con_el_cupo_de_clics_ocupado_la_busqueda_sigue_encontrando_plaza(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    provider, client = hanging
    with pytest.raises(UpstreamUnavailable):
        await provider.get_song_details(_VIDEO)
    assert client.busy == 1

    found = await asyncio.wait_for(provider.search_tracks("x", limit=5), timeout=2.0)

    assert len(found) == 0


async def test_un_clic_que_no_consigue_el_cupo_a_tiempo_falla_como_proveedor_no_disponible(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    provider, client = hanging
    first = asyncio.create_task(provider.get_song_details(_VIDEO))
    await _until(lambda: client.song_calls == 1)

    # Con cota propia: si el timeout no cubriera la espera del cupo, esto se
    # quedaría esperando y la prueba fallaría en vez de colgarse.
    with pytest.raises(UpstreamUnavailable):
        await asyncio.wait_for(provider.get_song_details(_VIDEO), timeout=2.0)

    assert client.song_calls == 1
    with pytest.raises(UpstreamUnavailable):
        await first


async def test_si_falla_la_adquisicion_general_el_cupo_se_suelta_una_vez_y_no_hay_hilo(
    hanging: tuple[YouTubeMusicCatalogProvider, _HangingClient],
) -> None:
    provider, client = hanging
    failing = _FailingAcquireSemaphore(4)
    click = _CountingSemaphore(1)
    provider._slots = failing  # noqa: SLF001
    provider._click_slots = click  # noqa: SLF001

    with pytest.raises(UpstreamUnavailable):
        await provider.get_song_details(_VIDEO)
    await asyncio.sleep(0.1)

    assert client.song_calls == 0
    assert failing.releases == 0
    assert click.releases == 1


async def test_si_falla_el_submit_se_suelta_cada_permiso_una_vez() -> None:
    client = _HangingClient()
    provider = YouTubeMusicCatalogProvider(client, click_timeout_s=_CLICK_TIMEOUT_S)
    general, click = _instrument(provider)
    await provider.aclose()
    provider._executor.shutdown(wait=True)  # noqa: SLF001 -- submit lanzará RuntimeError

    with pytest.raises(UpstreamUnavailable):
        await provider.get_song_details(_VIDEO)
    await asyncio.sleep(0.1)

    assert client.song_calls == 0
    assert (general.releases, click.releases) == (1, 1)
