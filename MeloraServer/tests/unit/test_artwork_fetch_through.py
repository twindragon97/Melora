"""Fetch-through de la ruta de bytes (m27-artwork §1.7, R-M3, M6), sin base ni red reales.

Reutiliza los dobles del paso 2: la fila se reclama con la condición `reclamable` y se
procesa con el mismo `_process`, no con una copia.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

from melora.media.artwork_fetch_store import ClaimedArtwork
from melora.media.image_host_limiter import ImageSlotClass
from tests.unit.test_artwork_fetch_step2 import (
    HOST,
    _claim,
    _FakeLimiter,
    _FakeStore,
    _Harness,
)


class _ThroughStore(_FakeStore):
    def __init__(self) -> None:
        super().__init__()
        self.claim_one_calls: list[tuple[uuid.UUID, int]] = []
        self.reclaimable: ClaimedArtwork | None = None

    async def claim_one(self, artwork_id: uuid.UUID, lease_seconds: int) -> ClaimedArtwork | None:
        await asyncio.sleep(0)
        self.claim_one_calls.append((artwork_id, lease_seconds))
        claim, self.reclaimable = self.reclaimable, None
        return claim


class _SlotLimiter(_FakeLimiter):
    def __init__(self) -> None:
        super().__init__()
        self.has_slot = True
        self.slot_checks: list[tuple[ImageSlotClass, str]] = []

    def has_slot_now(self, slot_class: ImageSlotClass, host: str) -> bool:
        self.slot_checks.append((slot_class, host))
        return self.has_slot


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Harness:
    built = _Harness(tmp_path, monkeypatch)
    built.store = _ThroughStore()  # type: ignore[assignment]
    built.limiter = _SlotLimiter()  # type: ignore[assignment]
    return built


def _store(harness: _Harness) -> _ThroughStore:
    return harness.store  # type: ignore[return-value]


def _limiter(harness: _Harness) -> _SlotLimiter:
    return harness.limiter  # type: ignore[return-value]


async def test_reclama_esa_fila_con_lease_y_la_descarga_por_el_cupo_de_portadas(
    harness: _Harness,
) -> None:
    claim = _claim()
    _store(harness).reclaimable = claim

    await asyncio.wait_for(harness.build().fetch_through(claim.artwork_id), timeout=5)

    assert _store(harness).claim_one_calls == [(claim.artwork_id, 60)]
    assert _limiter(harness).slot_checks == [(ImageSlotClass.COVER, HOST)]
    assert _limiter(harness).slot_classes == [ImageSlotClass.COVER]
    assert harness.fetcher.urls == [f"https://{HOST}/abc=w1280-h1280-l90-rj"]
    assert "publish" in _store(harness).names()


async def test_una_fila_no_reclamable_no_descarga_nada(harness: _Harness) -> None:
    # Con lease vigente o calendario de reintentos sin cumplir, `claim_one` devuelve None.
    artwork_id = uuid.uuid4()

    await asyncio.wait_for(harness.build().fetch_through(artwork_id), timeout=5)

    assert _store(harness).claim_one_calls == [(artwork_id, 60)]
    assert harness.fetcher.urls == []
    assert _store(harness).calls == []


async def test_sin_hueco_de_portadas_suelta_el_lease_sin_gastar_intento_ni_descargar(
    harness: _Harness,
) -> None:
    claim = _claim()
    _store(harness).reclaimable = claim
    _limiter(harness).has_slot = False

    await asyncio.wait_for(harness.build().fetch_through(claim.artwork_id), timeout=5)

    assert _store(harness).calls == [("defer", 0)]
    assert harness.fetcher.urls == []


async def test_a_los_3_segundos_se_rinde_y_la_descarga_sigue_en_segundo_plano(
    harness: _Harness,
) -> None:
    claim = _claim()
    _store(harness).reclaimable = claim
    harness.fetcher.gate = asyncio.Event()
    fetcher = harness.build()

    await asyncio.wait_for(fetcher.fetch_through(claim.artwork_id, wait_seconds=0.05), timeout=5)

    assert "publish" not in _store(harness).names()  # no llegó a tiempo
    harness.fetcher.gate.set()
    task = fetcher._through_tasks[claim.artwork_id]
    await asyncio.wait_for(task, timeout=5)
    assert "publish" in _store(harness).names()  # y aun así terminó
    assert claim.artwork_id not in fetcher._through_tasks


def test_la_espera_por_defecto_es_la_de_3_segundos() -> None:
    from melora.media.artwork_ingest import FETCH_THROUGH_WAIT_SECONDS

    assert FETCH_THROUGH_WAIT_SECONDS == 3.0


async def test_dos_peticiones_a_la_vez_reclaman_una_sola_vez(harness: _Harness) -> None:
    claim = _claim()
    _store(harness).reclaimable = claim
    harness.fetcher.gate = asyncio.Event()
    fetcher = harness.build()

    first = asyncio.create_task(fetcher.fetch_through(claim.artwork_id, wait_seconds=5))
    second = asyncio.create_task(fetcher.fetch_through(claim.artwork_id, wait_seconds=5))
    await asyncio.sleep(0.05)
    harness.fetcher.gate.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

    assert len(_store(harness).claim_one_calls) == 1
    assert harness.fetcher.urls == [f"https://{HOST}/abc=w1280-h1280-l90-rj"]


async def test_un_fallo_inesperado_no_escapa_a_la_peticion(harness: _Harness) -> None:
    claim = _claim()
    _store(harness).reclaimable = claim

    async def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    _store(harness).storage_usage = explode  # type: ignore[method-assign]

    await asyncio.wait_for(harness.build().fetch_through(claim.artwork_id), timeout=5)
