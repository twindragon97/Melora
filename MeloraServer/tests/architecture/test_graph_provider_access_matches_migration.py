"""La tupla de proveedores del módulo de acceso coincide con la del CHECK de la migración vigente."""

from __future__ import annotations

import ast

from melora.personalization.graph_provider_access import GRAPH_CAPABILITIES, GRAPH_PROVIDERS
from tests.architecture._source_tree import SRC_ROOT, parse

_MIGRATIONS_ROOT = SRC_ROOT / "migrations" / "versions"


def _latest_literal_tuple(name: str) -> tuple[str, ...]:
    found: tuple[str, ...] | None = None
    for path in sorted(_MIGRATIONS_ROOT.glob("[0-9]*.py")):
        for node in parse(path).body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets = [node.target]
            else:
                continue
            if name in [t.id for t in targets if isinstance(t, ast.Name)]:
                found = ast.literal_eval(node.value)
    assert found is not None, f"ninguna migración define {name}"
    return found


def test_las_capacidades_de_listenbrainz_coinciden_con_la_migracion() -> None:
    assert GRAPH_CAPABILITIES == _latest_literal_tuple("_LISTENBRAINZ_CAPABILITIES")


def test_los_proveedores_del_grafo_coinciden_con_la_migracion() -> None:
    assert GRAPH_PROVIDERS == _latest_literal_tuple("_GRAPH_PROVIDERS")
