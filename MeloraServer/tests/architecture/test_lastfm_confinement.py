"""A-L: los hosts de Last.fm y el cálculo de `api_sig` sólo viven en `providers/lastfm_client.py` (M21 §2.4).

Mismo método que A-P (`test_spotify_confinement.py`): se lee el texto, no se importa.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_GATEWAY_METHODS = frozenset({"get_token", "get_session"})
_GATED_CALLERS = frozenset({"_call", "_call_lastfm"})

PROVIDER = SRC_ROOT / "providers" / "lastfm_client.py"
#: Hosts y firma, uno a uno. La palabra «Last.fm» en comentarios y nombres de tabla no cuenta: no es un host.
_LASTFM_MARKERS = ("audioscrobbler", "www.last.fm", "api_sig")


def _offenders() -> list[str]:
    found = []
    for path in iter_python_files(SRC_ROOT):
        if path == PROVIDER:
            continue
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in _LASTFM_MARKERS):
            found.append(path.relative_to(SRC_ROOT).as_posix())
    return sorted(found)


def test_nada_de_hosts_ni_firma_de_lastfm_fuera_de_su_proveedor() -> None:
    assert _offenders() == [], "hosts o `api_sig` de Last.fm fuera de `providers/lastfm_client.py` (M21 §2.4)"


def _gateway_calls_outside_the_gate() -> list[int]:
    """Líneas de `link_service.py` donde se usa `gateway.get_token/get_session` sin pasarlo a la puerta.

    A-1 (M22 §10): toda llamada de auth pasa por `_call`/`_call_lastfm`, que consultan y escriben la
    puerta. Pasar la referencia como argumento es lo permitido; llamarla directa no.
    """
    tree = ast.parse((SRC_ROOT / "lastfm" / "link_service.py").read_text(encoding="utf-8"))
    guarded_arguments: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _GATED_CALLERS:
                guarded_arguments.update(id(arg) for arg in node.args)
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in _GATEWAY_METHODS
        and id(node) not in guarded_arguments
    )


def test_a1_toda_llamada_de_auth_pasa_por_la_puerta() -> None:
    assert _gateway_calls_outside_the_gate() == []


def test_a1_la_comprobacion_ve_las_llamadas_protegidas() -> None:
    """Sin esto la anterior pasa igual si renombran `_call_lastfm` y deja de haber argumentos protegidos."""
    tree = ast.parse((SRC_ROOT / "lastfm" / "link_service.py").read_text(encoding="utf-8"))
    uses = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in _GATEWAY_METHODS]
    assert len(uses) >= 2
    assert "_gate" in (SRC_ROOT / "lastfm" / "link_service.py").read_text(encoding="utf-8")


def test_la_comprobacion_ve_el_proveedor() -> None:
    """Sin esto la de arriba pasa igual con el proveedor movido o los marcadores obsoletos."""
    assert PROVIDER.is_file()
    text = PROVIDER.read_text(encoding="utf-8")
    assert all(marker in text for marker in _LASTFM_MARKERS)
    assert len(iter_python_files(SRC_ROOT)) >= 40
