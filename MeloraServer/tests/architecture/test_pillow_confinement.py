"""AT: Pillow solo lo importan `media/image_decode.py` y `media/image_cpu.py`.

m27-artwork §1.4 y [DA-7]: «nadie llama a Pillow directamente», para que toda
operacion pase por `image_cpu`. Tambien cubre la condicion de ADR-0029 §1.4 sobre
GHSA-654x-cwwv-5j9c: nada usa la exportacion Arrow de Pillow ni fija
`PILLOW_ALIGNMENT`. Con `ast`, sin importar, como el resto (`_source_tree.py`).
"""

from __future__ import annotations

from pathlib import Path

from tests.architecture._source_tree import (
    SRC_ROOT,
    imported_top_level_modules,
    iter_python_files,
    parse,
)

_ALLOWED = frozenset({"media/image_decode.py", "media/image_cpu.py"})
_MELORA_SERVER_ROOT = SRC_ROOT.parents[1]
_FORBIDDEN_TEXT = ("__arrow_c_array__", "__arrow_c_schema__", "PILLOW_ALIGNMENT")


def _relative(path: Path) -> str:
    return path.relative_to(SRC_ROOT).as_posix()


def test_solo_los_modulos_de_imagen_importan_pillow() -> None:
    offenders = sorted(
        _relative(path)
        for path in iter_python_files(SRC_ROOT)
        if "PIL" in imported_top_level_modules(parse(path)) and _relative(path) not in _ALLOWED
    )

    assert not offenders, f"Pillow solo vive en {sorted(_ALLOWED)}; lo importan: {offenders}"


def test_la_comprobacion_ve_el_modulo_que_si_importa_pillow() -> None:
    importers = {
        _relative(path)
        for path in iter_python_files(SRC_ROOT)
        if "PIL" in imported_top_level_modules(parse(path))
    }

    assert "media/image_decode.py" in importers, "la deteccion no ve el import real de Pillow"


def test_nada_usa_la_exportacion_arrow_ni_fija_pillow_alignment() -> None:
    files = iter_python_files(SRC_ROOT) + [
        path
        for pattern in ("Dockerfile*", "docker-compose*.yml", "*.env", ".env*")
        for path in _MELORA_SERVER_ROOT.glob(pattern)
    ]
    assert len(files) >= 40, "no se recorrio el codigo"
    offenders = sorted(
        f"{path.name}: {needle}"
        for path in files
        if path.is_file()
        for needle in _FORBIDDEN_TEXT
        if needle in path.read_text(encoding="utf-8", errors="replace")
    )

    assert not offenders, f"GHSA-654x-cwwv-5j9c (ADR-0029 §1.4): {offenders}"
