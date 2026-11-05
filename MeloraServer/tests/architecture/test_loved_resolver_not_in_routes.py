"""AT M22b A14: ninguna ruta HTTP resuelve en nombre del sistema ni usa `LovedResolver`.

`system_actor=True` salta el tope diario del usuario (`matching/service.py`); sólo el runner de loved,
dentro del proceso `api` pero fuera de las rutas, puede usarlo. Se lee con `ast`, sin importar nada.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import HTTP_INTERFACE_ROOT, iter_python_files, parse

_ROUTES_ROOT = HTTP_INTERFACE_ROOT / "routes"


def _is_system_actor_true(call: ast.Call) -> bool:
    return any(
        keyword.arg == "system_actor"
        and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False)
        for keyword in call.keywords
    )


def _offences(tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_system_actor_true(node):
            found.append(f"línea {node.lineno}: llamada con system_actor")
        if isinstance(node, ast.Name) and node.id == "LovedResolver":
            found.append(f"línea {node.lineno}: LovedResolver")
        if isinstance(node, ast.Attribute) and node.attr == "LovedResolver":
            found.append(f"línea {node.lineno}: LovedResolver")
        if isinstance(node, ast.ImportFrom) and any(alias.name == "LovedResolver" for alias in node.names):
            found.append(f"línea {node.lineno}: import de LovedResolver")
    return found


def test_ninguna_ruta_usa_system_actor_ni_el_resolvedor_de_loved() -> None:
    files = iter_python_files(_ROUTES_ROOT)
    assert files, "no se encontraron rutas: la prueba no estaría comprobando nada"
    offenders = {
        path.name: offences for path in files if (offences := _offences(parse(path)))
    }
    assert not offenders, f"las rutas no pueden resolver como sistema (A14): {offenders}"


def test_la_deteccion_ve_los_dos_patrones() -> None:
    tree = ast.parse("from x import LovedResolver\nservice.resolve_queued(a, system_actor=True)\n")
    assert len(_offences(tree)) == 2
