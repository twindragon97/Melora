"""El código de `src` no importa paquetes que sólo se instalan para desarrollo.

La imagen de Docker instala `[project] dependencies` y no el grupo `dev`. Un
`import` de un paquete que sólo está en `dev` pasa todas las pruebas -- el
entorno de pruebas sí lo tiene -- y rompe el contenedor al arrancar. Pasó el
2026-10-17 con `httpx` en el adaptador de MusicBrainz: el worker entró en bucle
de reinicios con `ModuleNotFoundError` y ninguna prueba lo vio.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"

# Nombre de distribución -> nombre con el que se importa, cuando no coinciden.
_IMPORT_NAMES = {"pytest-asyncio": "pytest_asyncio"}


def _distribution_name(requirement: str) -> str:
    return re.split(r"[\[<>=!~ ;]", requirement, maxsplit=1)[0].strip().lower()


def _dev_only_import_names() -> set[str]:
    project = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    runtime = {_distribution_name(r) for r in project["project"]["dependencies"]}
    dev = {_distribution_name(r) for r in project["dependency-groups"]["dev"]}
    return {_IMPORT_NAMES.get(name, name.replace("-", "_")) for name in dev - runtime}


def _top_level_imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_src_no_importa_paquetes_que_solo_estan_en_dev() -> None:
    dev_only = _dev_only_import_names()
    offenders = sorted(
        (path.relative_to(SRC_ROOT).as_posix(), name)
        for path in iter_python_files(SRC_ROOT)
        for name in _top_level_imports(path) & dev_only
    )
    assert offenders == []
