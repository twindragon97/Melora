"""Utilidades compartidas de análisis estático para las pruebas de arquitectura.

Las pruebas AT-1..AT-3 (ADR-0010 §1.5) se apoyan en `ast`, nunca en
importar el código: importar un módulo que rompiera el confinamiento
ejecutaría exactamente el `import fastapi` que la prueba debe detectar
antes de que ocurra.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "melora"
HTTP_INTERFACE_ROOT = SRC_ROOT / "interfaces" / "http"
ENTRYPOINTS_ROOT = SRC_ROOT / "entrypoints"
WORKER_ROOT = SRC_ROOT / "worker"


def iter_python_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path
        for path in root.rglob("*.py")
        if "__pycache__" not in path.parts
    )


def is_under(path: Path, ancestor: Path) -> bool:
    try:
        path.relative_to(ancestor)
    except ValueError:
        return False
    return True


def domain_python_files() -> list[Path]:
    """Todo `src/melora/**/*.py` salvo el subárbol `interfaces/http/`."""
    return [
        path
        for path in iter_python_files(SRC_ROOT)
        if not is_under(path, HTTP_INTERFACE_ROOT)
    ]


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported_top_level_modules(tree: ast.Module) -> set[str]:
    """Nombres de módulo de nivel superior importados en el fichero.

    Los imports relativos (`from . import x`, `node.level > 0`) son del
    propio paquete `melora` y no pueden ser una dependencia externa.
    """
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:
                modules.add(node.module.split(".")[0])
    return modules


def referenced_identifiers(tree: ast.Module) -> set[str]:
    """Todo nombre simple y todo atributo referenciado en el fichero.

    Cubre tanto `HTTPException(...)` (un `Name`) como
    `fastapi.responses.JSONResponse(...)` (un `Attribute`), sin depender de
    cómo se haya importado el símbolo.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names
