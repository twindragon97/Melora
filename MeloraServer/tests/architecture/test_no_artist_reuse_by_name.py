"""AT-10: el camino de alta no reutiliza un artista por nombre (D-206, ADR-0025 §3).

Dos artistas con el mismo nombre normalizado son dos artistas. Se comprueba con
`ast`, sin importar el código: ningún módulo de `src` nombra
`find_reusable_artist`, y ninguna cadena SQL de los módulos del camino de alta
filtra por `name_normalized` con un `WHERE`.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_ALTA_MODULES = (
    "catalog/materialization.py",
    "catalog/artist_identity.py",
    "catalog/search_result_materialization.py",
)


def _string_constants(source: str) -> list[str]:
    return [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_find_reusable_artist_ya_no_existe() -> None:
    offenders = [
        path.relative_to(SRC_ROOT).as_posix()
        for path in iter_python_files(SRC_ROOT)
        if "find_reusable_artist" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_el_camino_de_alta_no_consulta_artist_por_nombre_normalizado() -> None:
    offenders = []
    for relative in _ALTA_MODULES:
        source = (SRC_ROOT / relative).read_text(encoding="utf-8")
        for constant in _string_constants(source):
            lowered = constant.lower()
            if "where" in lowered and "name_normalized" in lowered:
                offenders.append((relative, constant))
    assert offenders == []
