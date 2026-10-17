"""AT: `melora.library` no importa `melora.playback` (M9 §2.1, M10 S2).

El store de likes vive en `library` y pagina con el cursor de
`platform/pagination.py`. Si `library` importara `playback`, el cursor tendría
que seguir viviendo en el historial y los dos paquetes quedarían acoplados por
un ciclo en cuanto `playback` quisiera leer algo de la biblioteca.

Se analiza con `ast` y no importando, por el mismo motivo que el resto de
pruebas de este directorio (`_source_tree.py`).
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT, iter_python_files, parse

LIBRARY_ROOT = SRC_ROOT / "library"
_FORBIDDEN_PACKAGE = "melora.playback"


def _imports_playback(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_is_playback(alias.name) for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module is not None:
                if _is_playback(node.module):
                    return True
                if node.module == "melora" and any(
                    alias.name == "playback" for alias in node.names
                ):
                    return True
            elif node.level > 0 and _relative_reaches_playback(node):
                return True
    return False


def _is_playback(module: str) -> bool:
    return module == _FORBIDDEN_PACKAGE or module.startswith(_FORBIDDEN_PACKAGE + ".")


def _relative_reaches_playback(node: ast.ImportFrom) -> bool:
    """`from ..playback import x` desde `melora/library/`: sube a `melora` y baja a `playback`."""
    if node.level != 2:
        return False
    if node.module is not None:
        return node.module == "playback" or node.module.startswith("playback.")
    return any(alias.name == "playback" for alias in node.names)


def _offending_files() -> list[Path]:
    return [path for path in iter_python_files(LIBRARY_ROOT) if _imports_playback(parse(path))]


def test_library_no_importa_playback() -> None:
    offenders = sorted(path.relative_to(SRC_ROOT).as_posix() for path in _offending_files())
    assert not offenders, (
        "`melora.library` no puede importar `melora.playback` (M9 §2.1); lo que "
        f"comparten vive en `platform/`. Lo importan: {offenders}"
    )


def test_la_comprobacion_ve_de_verdad_library() -> None:
    """Sin esto, la de arriba aprueba igual recorriendo cero ficheros."""
    nombres = {path.relative_to(SRC_ROOT).as_posix() for path in iter_python_files(LIBRARY_ROOT)}
    assert "library/playlist_store.py" in nombres, "la deteccion no ve el paquete library"


def test_el_detector_reconoce_las_formas_de_import() -> None:
    for source in (
        "import melora.playback",
        "import melora.playback.history_store",
        "from melora.playback import history_store",
        "from melora.playback.history_store import list_history",
        "from melora import playback",
        "from ..playback import history_store",
        "from ..playback.history_store import list_history",
    ):
        assert _imports_playback(ast.parse(source)), source
    for source in (
        "from melora.platform.pagination import encode_cursor",
        "from melora.library import models",
        "import melora.playbackish",
        "from . import rules",
    ):
        assert not _imports_playback(ast.parse(source)), source
