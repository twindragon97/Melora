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


def _folded_string(node: ast.AST) -> str | None:
    """El texto de un literal, o de literales sumados con `+`, para que partir
    una consulta en dos no la esconda de esta prueba."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _folded_string(node.left), _folded_string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _string_constants(source: str) -> list[str]:
    folded = (_folded_string(node) for node in ast.walk(ast.parse(source)))
    return [value for value in folded if value is not None]


def _filters_by_normalized_name(sql: str) -> bool:
    # Leer `name_normalized` en el SELECT está permitido (la salvaguarda de
    # §7.12 lo compara tras decidir por id); filtrar por él después del WHERE no.
    lowered = sql.lower()
    where = lowered.find("where")
    return where != -1 and "name_normalized" in lowered[where:]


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
            if _filters_by_normalized_name(constant):
                offenders.append((relative, constant))
    assert offenders == []
