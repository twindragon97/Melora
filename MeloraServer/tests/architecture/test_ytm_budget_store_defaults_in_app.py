"""AT M22b A7: el `api` construye `PostgresYtmBudgetStore` sin argumentos con nombre.

El presupuesto de YouTube Music es compartido con el `worker`: si `app.py` pasara ritmo o capacidad
propios, `api` y `worker` dejarían de tener el mismo. Se lee con `ast`, sin importar nada.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import HTTP_INTERFACE_ROOT, parse

_APP = HTTP_INTERFACE_ROOT / "app.py"
_STORE = "PostgresYtmBudgetStore"


def _store_calls(tree: ast.Module) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == _STORE)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == _STORE)
        )
    ]


def _keyword_lines(tree: ast.Module) -> list[int]:
    return [call.lineno for call in _store_calls(tree) if call.keywords]


def test_app_construye_el_almacen_de_presupuesto_ytm_sin_argumentos_con_nombre() -> None:
    tree = parse(_APP)
    assert _store_calls(tree), "app.py ya no construye el almacén: la prueba no comprobaría nada"
    assert not _keyword_lines(tree), (
        f"{_STORE} con argumentos con nombre en app.py (líneas {_keyword_lines(tree)}): "
        "api y worker deben compartir ritmo y capacidad (A7)"
    )


def test_la_deteccion_ve_los_argumentos_con_nombre() -> None:
    tree = ast.parse(f"{_STORE}(engine, capacity=3)\n{_STORE}(engine)\n")
    assert _keyword_lines(tree) == [1]
