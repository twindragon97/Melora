"""AT M23b (generation §10): confinamiento del paquete `melora.personalization`.

1. No importa `melora.acquisition` (ni submódulos) ni `melora.providers.lastfm_client`.
2. No escribe en `match_resolution`: ningún literal SQL de INSERT/UPDATE/DELETE.

Se analiza con `ast`, sin importar el código (ver `_source_tree.py`).
"""

from __future__ import annotations

import ast
import re

from tests.architecture._source_tree import SRC_ROOT, iter_python_files, parse

PERSONALIZATION_ROOT = SRC_ROOT / "personalization"
_FORBIDDEN_MODULES = ("melora.acquisition", "melora.providers.lastfm_client")
_MATCH_RESOLUTION_WRITE = re.compile(
    r"\b(insert\s+into|update|delete\s+from)\s+match_resolution\b", re.IGNORECASE
)


def _is_forbidden(module: str) -> bool:
    return any(module == m or module.startswith(m + ".") for m in _FORBIDDEN_MODULES)


def _imports_forbidden(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_is_forbidden(alias.name) for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module is not None:
                if _is_forbidden(node.module):
                    return True
                if node.module == "melora" and any(
                    alias.name == "acquisition" for alias in node.names
                ):
                    return True
                if node.module == "melora.providers" and any(
                    alias.name == "lastfm_client" for alias in node.names
                ):
                    return True
            elif node.level > 0 and _relative_reaches_forbidden(node):
                return True
    return False


def _relative_reaches_forbidden(node: ast.ImportFrom) -> bool:
    """Desde `melora/personalization/`, `..` es `melora`."""
    if node.level != 2:
        return False
    if node.module is None:
        return any(alias.name == "acquisition" for alias in node.names)
    return _is_forbidden("melora." + node.module) or (
        node.module == "providers" and any(a.name == "lastfm_client" for a in node.names)
    )


def _writes_match_resolution(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and _MATCH_RESOLUTION_WRITE.search(node.value)
        for node in ast.walk(tree)
    )


def _relative_names(check) -> list[str]:
    return sorted(
        path.relative_to(SRC_ROOT).as_posix()
        for path in iter_python_files(PERSONALIZATION_ROOT)
        if check(parse(path))
    )


def test_personalization_no_importa_acquisition_ni_lastfm_client() -> None:
    offenders = _relative_names(_imports_forbidden)
    assert not offenders, (
        "`melora.personalization` no puede importar `melora.acquisition` ni "
        f"`melora.providers.lastfm_client` (M23b §10). Lo importan: {offenders}"
    )


def test_personalization_no_escribe_en_match_resolution() -> None:
    offenders = _relative_names(_writes_match_resolution)
    assert not offenders, (
        "`melora.personalization` no puede escribir en `match_resolution` "
        f"(M23b §10). Literales SQL de escritura en: {offenders}"
    )


def test_la_comprobacion_ve_de_verdad_personalization() -> None:
    nombres = {p.relative_to(SRC_ROOT).as_posix() for p in iter_python_files(PERSONALIZATION_ROOT)}
    assert "personalization/profile.py" in nombres, "la deteccion no ve el paquete"


def test_los_detectores_reconocen_sus_formas() -> None:
    for source in (
        "import melora.acquisition",
        "import melora.acquisition.jobs",
        "from melora.acquisition import jobs",
        "from melora import acquisition",
        "from ..acquisition import jobs",
        "from ..acquisition.jobs import x",
        "from melora.providers.lastfm_client import LastfmClient",
        "from melora.providers import lastfm_client",
        "from ..providers.lastfm_client import LastfmClient",
    ):
        assert _imports_forbidden(ast.parse(source)), source
    for source in (
        "from melora.lastfm.readiness_policy import x",
        "from melora.providers.lastfm_signal_parsers import x",
        "import melora.acquisitionish",
        "from . import profile",
    ):
        assert not _imports_forbidden(ast.parse(source)), source
    for source in (
        'text("INSERT INTO match_resolution (a) VALUES (1)")',
        'text("update   match_resolution SET a = 1")',
        'text("DELETE FROM match_resolution WHERE a = 1")',
    ):
        assert _writes_match_resolution(ast.parse(source)), source
    for source in (
        'text("SELECT * FROM match_resolution")',
        'text("INSERT INTO other_table VALUES (1)")',
    ):
        assert not _writes_match_resolution(ast.parse(source)), source
