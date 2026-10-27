"""Derivados WebP perezosos (m27-artwork §1.7, S7b), con Pillow y disco reales en `tmp_path`.

`image_cpu` es el real (o uno que cuenta llamadas): lo que se prueba es la orquestación y la
imagen resultante. La concurrencia entre procesos y la base real son de T2.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from melora.media.artwork_files import InvalidArtworkPathError, derivative_path
from melora.media.artwork_fetch_store import StorageUsage
from melora.media.artwork_ingest import ArtworkStorageLimits
from melora.media.derivatives import ArtworkDerivatives, DerivativeUnavailableError
from melora.media.image_cpu import ImageCpu, ImageCpuBusyError

HASH = "cd" * 32
GIB = 1024**3
LIMITS = ArtworkStorageLimits(storage_budget_bytes=10 * GIB, min_free_bytes=GIB)
EXIF_MARKER = b"Exif\x00\x00II*\x00\x08\x00\x00\x00\x00\x00\x00\x00"


class _CountingImageCpu(ImageCpu):
    def __init__(self, threads: int = 4) -> None:
        super().__init__(threads)
        self.runs = 0

    async def run_within(self, wait_seconds: float, function: Any, *args: Any, **kwargs: Any) -> Any:
        self.runs += 1
        return await super().run_within(wait_seconds, function, *args, **kwargs)


class _FakeBudget:
    """Cada medición devuelve el siguiente `total_bytes` (el último se repite)."""

    def __init__(self, totals: list[int], freed: int = 1) -> None:
        self._totals = totals
        self._freed = freed
        self.measurements = 0
        self.make_room_calls = 0

    async def storage_usage(self) -> StorageUsage:
        index = min(self.measurements, len(self._totals) - 1)
        self.measurements += 1
        return StorageUsage(total_bytes=self._totals[index], persistent_bytes=0)

    async def make_room(self) -> int:
        self.make_room_calls += 1
        return self._freed


def _artwork_dir(root: Path) -> Path:
    return root / "artwork" / HASH[:2] / HASH


def _write_original(root: Path, width: int, height: int, *, with_exif: bool = False) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (width, height), (200, 30, 90))
    if with_exif:
        exif = Image.Exif()
        exif[0x010F] = "SecretCamera"
        image.save(buffer, format="JPEG", exif=exif)
    else:
        image.save(buffer, format="JPEG")
    directory = _artwork_dir(root)
    directory.mkdir(parents=True)
    (directory / "original.jpg").write_bytes(buffer.getvalue())
    return buffer.getvalue()


def _build(
    root: Path,
    image_cpu: ImageCpu | None = None,
    *,
    slot_wait_seconds: float = 2.0,
    free_bytes: int = 100 * GIB,
    budget: _FakeBudget | None = None,
) -> ArtworkDerivatives:
    budget = budget or _FakeBudget([0])
    return ArtworkDerivatives(
        artwork_root=root / "artwork",
        image_cpu=image_cpu or ImageCpu(),
        limits=LIMITS,
        storage_usage=budget.storage_usage,
        make_room=budget.make_room,
        slot_wait_seconds=slot_wait_seconds,
        free_bytes=lambda path: free_bytes,
    )


def _open(content: bytes) -> Image.Image:
    return Image.open(io.BytesIO(content))


async def test_se_genera_en_la_primera_peticion_y_la_segunda_sale_de_disco(tmp_path: Path) -> None:
    _write_original(tmp_path, 1000, 1000)
    image_cpu = _CountingImageCpu()
    derivatives = _build(tmp_path, image_cpu)

    first = await derivatives.render(HASH, "p2")
    stored = derivative_path(tmp_path / "artwork", HASH, "p2")
    second = await derivatives.render(HASH, "p2")

    assert stored.is_file()
    assert stored.read_bytes() == first == second
    assert image_cpu.runs == 1


async def test_el_lado_mayor_es_el_del_perfil_y_se_conserva_la_proporcion(tmp_path: Path) -> None:
    _write_original(tmp_path, 1000, 500)

    content = await _build(tmp_path).render(HASH, "p1")

    assert _open(content).size == (192, 96)


async def test_nunca_se_amplia_un_original_menor_que_el_perfil(tmp_path: Path) -> None:
    _write_original(tmp_path, 100, 80)

    content = await _build(tmp_path).render(HASH, "p5")

    assert _open(content).size == (100, 80)


async def test_el_derivado_es_webp_sin_exif(tmp_path: Path) -> None:
    original = _write_original(tmp_path, 600, 600, with_exif=True)
    assert b"SecretCamera" in original  # la prueba solo vale si el original sí lo trae

    content = await _build(tmp_path).render(HASH, "p2")

    image = _open(content)
    assert image.format == "WEBP"
    assert "exif" not in image.info
    assert len(image.getexif()) == 0
    assert b"SecretCamera" not in content


async def test_nunca_se_sirve_el_original(tmp_path: Path) -> None:
    original = _write_original(tmp_path, 300, 300)

    content = await _build(tmp_path).render(HASH, "p3")

    assert content != original
    assert content[:4] == b"RIFF" and content[8:12] == b"WEBP"


async def test_sin_original_en_disco_no_hay_derivado_ni_500(tmp_path: Path) -> None:
    with pytest.raises(DerivativeUnavailableError):
        await _build(tmp_path).render(HASH, "p2")


async def test_un_original_corrupto_no_hay_derivado(tmp_path: Path) -> None:
    _artwork_dir(tmp_path).mkdir(parents=True)
    (_artwork_dir(tmp_path) / "original.jpg").write_bytes(b"\xff\xd8 no es una imagen")

    with pytest.raises(DerivativeUnavailableError):
        await _build(tmp_path).render(HASH, "p2")


async def test_un_hash_o_perfil_invalidos_no_construyen_ruta(tmp_path: Path) -> None:
    derivatives = _build(tmp_path)

    with pytest.raises(InvalidArtworkPathError):
        await derivatives.render("../../etc/passwd", "p2")
    with pytest.raises(InvalidArtworkPathError):
        await derivatives.render(HASH, "original")


async def test_el_temporal_no_se_queda_y_el_derivado_queda_publicado(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)

    await _build(tmp_path).render(HASH, "p1")

    temp_directory = tmp_path / "artwork" / ".tmp"
    assert list(temp_directory.iterdir()) == []
    assert (_artwork_dir(tmp_path) / "p1.webp").is_file()


async def test_bajo_el_minimo_libre_se_sirve_sin_guardar(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)

    content = await _build(tmp_path, free_bytes=GIB // 2).render(HASH, "p1")

    assert _open(content).format == "WEBP"
    assert not (_artwork_dir(tmp_path) / "p1.webp").exists()


OVER_BUDGET = 6 * GIB  # (6 GiB + derivado) * STORAGE_FACTOR > 10 GiB


async def test_dentro_del_presupuesto_se_guarda_sin_desalojar(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)
    budget = _FakeBudget([GIB])

    await _build(tmp_path, budget=budget).render(HASH, "p1")

    assert (_artwork_dir(tmp_path) / "p1.webp").is_file()
    assert budget.make_room_calls == 0


async def test_sobre_el_presupuesto_desaloja_una_vez_y_guarda_si_hay_hueco(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)
    budget = _FakeBudget([OVER_BUDGET, GIB])

    await _build(tmp_path, budget=budget).render(HASH, "p1")

    assert budget.make_room_calls == 1
    assert budget.measurements == 2
    assert (_artwork_dir(tmp_path) / "p1.webp").is_file()


async def test_sobre_el_presupuesto_sin_hueco_se_sirve_sin_guardar(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)
    budget = _FakeBudget([OVER_BUDGET])

    content = await _build(tmp_path, budget=budget).render(HASH, "p1")

    assert budget.make_room_calls == 1
    assert _open(content).format == "WEBP"
    assert not (_artwork_dir(tmp_path) / "p1.webp").exists()


async def test_si_el_desalojo_no_libera_nada_no_se_remide_y_se_sirve_sin_guardar(
    tmp_path: Path,
) -> None:
    _write_original(tmp_path, 500, 500)
    budget = _FakeBudget([OVER_BUDGET, GIB], freed=0)

    content = await _build(tmp_path, budget=budget).render(HASH, "p1")

    assert budget.measurements == 1
    assert _open(content).format == "WEBP"
    assert not (_artwork_dir(tmp_path) / "p1.webp").exists()


async def test_peticiones_simultaneas_comparten_una_sola_generacion(tmp_path: Path) -> None:
    _write_original(tmp_path, 1200, 1200)
    image_cpu = _CountingImageCpu()
    derivatives = _build(tmp_path, image_cpu)

    results = await asyncio.wait_for(
        asyncio.gather(*(derivatives.render(HASH, "p4") for _ in range(6))), timeout=10
    )

    assert image_cpu.runs == 1
    assert len({bytes(result) for result in results}) == 1


async def test_perfiles_distintos_no_comparten_generacion(tmp_path: Path) -> None:
    _write_original(tmp_path, 1200, 1200)
    image_cpu = _CountingImageCpu()
    derivatives = _build(tmp_path, image_cpu)

    first, second = await asyncio.gather(derivatives.render(HASH, "p1"), derivatives.render(HASH, "p2"))

    assert image_cpu.runs == 2
    assert _open(first).size == (192, 192) and _open(second).size == (320, 320)


async def test_sin_hueco_en_image_cpu_en_el_plazo_es_busy_y_no_genera(tmp_path: Path) -> None:
    _write_original(tmp_path, 500, 500)
    image_cpu = ImageCpu(threads=1)
    await image_cpu._slots.acquire()  # el único hueco está ocupado y no se libera
    derivatives = _build(tmp_path, image_cpu, slot_wait_seconds=0.05)

    # El plazo exterior es la red: sin el tope de espera esta prueba se cuelga y falla aquí.
    with pytest.raises(ImageCpuBusyError):
        await asyncio.wait_for(derivatives.render(HASH, "p1"), timeout=5)

    assert not (_artwork_dir(tmp_path) / "p1.webp").exists()


async def test_image_cpu_espera_hueco_pero_no_corta_el_trabajo_en_marcha() -> None:
    image_cpu = ImageCpu(threads=1)

    async def slow_job() -> str:
        return await image_cpu.run_within(2.0, lambda: "hecho")

    assert await asyncio.wait_for(slow_job(), timeout=5) == "hecho"
    # el hueco se devolvió: otro trabajo entra enseguida
    assert await asyncio.wait_for(image_cpu.run_within(0.05, lambda: 1), timeout=5) == 1
