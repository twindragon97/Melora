"""AT M22b A14: ninguna ruta HTTP resuelve en nombre del sistema ni usa `LovedResolver`.

`system_actor=True` salta el tope diario del usuario (`matching/service.py`); sólo el runner de loved,
dentro del proceso `api` pero fuera de las rutas, puede usarlo. Se lee con `ast`, sin importar nada.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.architecture._source_tree import HTTP_INTERFACE_ROOT, SRC_ROOT, iter_python_files, parse

_ROUTES_ROOT = HTTP_INTERFACE_ROOT / "routes"


def _is_system_actor_true(call: ast.Call) -> bool:
    return any(
        keyword.arg == "system_actor"
        and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False)
        for keyword in call.keywords
    )


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _is_resolve_queued_with_kwargs(call: ast.Call) -> bool:
    """`resolve_queued(**opciones)` podría esconder `system_actor=True` a la detección por nombre."""
    return _called_name(call) == "resolve_queued" and any(keyword.arg is None for keyword in call.keywords)


_RUNNER_NAMES = frozenset({"LovedSyncRunner", "loved_sync_runner"})
_RUNNER_CALLS = frozenset({"run_phase_b", "run_turn"})


def _runner_offences(tree: ast.Module) -> list[str]:
    """Las rutas no manejan el runner de loved: ni su clase, ni el atributo, ni sus turnos."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _RUNNER_NAMES:
            found.append(f"línea {node.lineno}: {node.id}")
        if isinstance(node, ast.Attribute) and node.attr in _RUNNER_NAMES:
            found.append(f"línea {node.lineno}: {node.attr}")
        if isinstance(node, ast.ImportFrom) and any(alias.name in _RUNNER_NAMES for alias in node.names):
            found.append(f"línea {node.lineno}: import del runner de loved")
        if isinstance(node, ast.Call) and _called_name(node) in _RUNNER_CALLS:
            found.append(f"línea {node.lineno}: llamada a {_called_name(node)}")
    return found


def _offences(tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_system_actor_true(node):
            found.append(f"línea {node.lineno}: llamada con system_actor")
        if isinstance(node, ast.Call) and _is_resolve_queued_with_kwargs(node):
            found.append(f"línea {node.lineno}: resolve_queued con **kwargs (system_actor oculto)")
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


def test_ninguna_ruta_maneja_el_runner_de_loved() -> None:
    files = iter_python_files(_ROUTES_ROOT)
    assert files, "no se encontraron rutas: la prueba no estaría comprobando nada"
    offenders = {
        path.name: offences for path in files if (offences := _runner_offences(parse(path)))
    }
    assert not offenders, f"las rutas no pueden manejar el runner de loved (A29): {offenders}"


# Lista blanca explícita (R71). Rutas relativas a `src/melora`, con `/`.
_RESOLVER_ALLOWED = frozenset(
    {
        "lastfm/loved_sync_runner.py",
        "lastfm/loved_resolver.py",
        "interfaces/http/app.py",
    }
)
_SYSTEM_ACTOR_ALLOWED = frozenset({"lastfm/loved_resolver.py"})


def _resolver_uses(tree: ast.Module) -> list[str]:
    return [o for o in _offences(tree) if "LovedResolver" in o]


def _system_actor_uses(tree: ast.Module) -> list[str]:
    return [o for o in _offences(tree) if "system_actor" in o]


def _relative(path: Path) -> str:
    return path.relative_to(SRC_ROOT).as_posix()


def test_loved_resolver_y_system_actor_solo_en_la_lista_blanca() -> None:
    files = iter_python_files(SRC_ROOT)
    assert files, "no se encontró el árbol de fuentes: la prueba no comprobaría nada"
    resolver_offenders: dict[str, list[str]] = {}
    actor_offenders: dict[str, list[str]] = {}
    for path in files:
        relative = _relative(path)
        tree = parse(path)
        if relative not in _RESOLVER_ALLOWED and (uses := _resolver_uses(tree)):
            resolver_offenders[relative] = uses
        if relative not in _SYSTEM_ACTOR_ALLOWED and (uses := _system_actor_uses(tree)):
            actor_offenders[relative] = uses
    assert not resolver_offenders, f"LovedResolver fuera de la lista blanca (A14): {resolver_offenders}"
    assert not actor_offenders, f"system_actor fuera de la lista blanca (A14): {actor_offenders}"


def test_la_lista_blanca_apunta_a_ficheros_que_existen() -> None:
    for relative in _RESOLVER_ALLOWED | _SYSTEM_ACTOR_ALLOWED:
        assert (SRC_ROOT / relative).is_file(), f"la lista blanca apunta a un fichero inexistente: {relative}"


def test_la_deteccion_ve_los_dos_patrones() -> None:
    tree = ast.parse("from x import LovedResolver\nservice.resolve_queued(a, system_actor=True)\n")
    assert len(_offences(tree)) == 2


def test_la_deteccion_ve_resolve_queued_con_kwargs() -> None:
    tree = ast.parse("service.resolve_queued(a, **opciones)\nservice.resolve_queued(a, b=1)\n")
    offences = _offences(tree)
    assert len(offences) == 1
    assert "**kwargs" in offences[0]


def test_la_deteccion_ve_los_patrones_del_runner() -> None:
    tree = ast.parse(
        "from x import LovedSyncRunner\n"
        "state.loved_sync_runner\n"
        "runner.run_phase_b(r, n)\n"
        "run_turn()\n"
        "LovedSyncRunner(a)\n"
    )
    assert len(_runner_offences(tree)) == 5
    assert _runner_offences(ast.parse("otro.metodo()\nx = 1\n")) == []
