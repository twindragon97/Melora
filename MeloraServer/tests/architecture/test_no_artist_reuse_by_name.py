"""AT-10: el camino de alta no reutiliza un artista por nombre (D-206, ADR-0025 §3).

Dos artistas con el mismo nombre normalizado son dos artistas. Se comprueba con
`ast`, sin importar el código: ningún módulo de `src` nombra
`find_reusable_artist`, y ninguna cadena SQL de los módulos del camino de alta
filtra por `name_normalized` con un `WHERE`.
"""

from __future__ import annotations

import ast
import re

import pytest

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


# `name_normalized` como operando de una comparación, en un WHERE o en un
# JOIN ... ON: `name_normalized = x`, `x = a.name_normalized`, `IN`, `LIKE`...
_COMPARED_NAME = re.compile(
    r"name_normalized\s*(=|<>|!=|\bin\b|\blike\b|\bilike\b|%)"
    r"|(=|<>|!=|\bin\b|\blike\b|\bilike\b|%)\s*(\w+\.)?name_normalized"
)


def _filters_by_normalized_name(sql: str) -> bool:
    # Leerlo en la lista del SELECT está permitido (la salvaguarda de §7.12 lo
    # compara en Python tras decidir por id); compararlo en SQL, en cualquier
    # sitio, es buscar un artista por nombre.
    return _COMPARED_NAME.search(sql.lower()) is not None


def test_find_reusable_artist_ya_no_existe() -> None:
    offenders = [
        path.relative_to(SRC_ROOT).as_posix()
        for path in iter_python_files(SRC_ROOT)
        if "find_reusable_artist" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.parametrize(
    ("source", "flagged"),
    [
        ('X = "SELECT a.id FROM artist a JOIN t ON a.name_normalized = :n"', True),
        ('X = "SELECT id FROM artist WHERE name_normalized IN (:a, :b)"', True),
        ('X = "SELECT id FROM artist WHERE :n = artist.name_normalized"', True),
        ('X = "SELECT id FROM artist WHERE " + "name_normalized = :n"', True),
        ('X = "SELECT a.name_normalized FROM artist a WHERE a.id = :id"', False),
    ],
)
def test_la_regla_detecta_comparaciones_y_deja_leer_la_columna(source: str, flagged: bool) -> None:
    # Sin esto, una regex rota dejaría la prueba de arriba en verde sin mirar nada.
    found = [sql for sql in _string_constants(source) if _filters_by_normalized_name(sql)]
    assert bool(found) is flagged


def test_el_camino_de_alta_no_consulta_artist_por_nombre_normalizado() -> None:
    offenders = []
    for relative in _ALTA_MODULES:
        source = (SRC_ROOT / relative).read_text(encoding="utf-8")
        for constant in _string_constants(source):
            if _filters_by_normalized_name(constant):
                offenders.append((relative, constant))
    assert offenders == []
