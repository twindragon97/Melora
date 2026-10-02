"""El *break-glass* del Owner (D-101) no tiene ruta HTTP, ni siquiera deshabilitada.

ADR-0011 §413: el contrato no debe ni insinuarlo. Un procedimiento que solo
puede ejecutar quien tiene el host deja de serlo el día que alguien lo expone
"para comodidad", así que este es el aviso para un hito futuro: si una ruta
llevase `break` o `glass` en su camino, esta prueba falla y obliga a decidirlo
de nuevo por escrito en vez de añadirla sin notarlo.

Se comprueba el camino de cada ruta registrada y también su nombre. No se mira
el esquema OpenAPI: la aplicación lo tiene desactivado (`openapi_url=None`), así
que estaría vacío y la prueba sería un verde vacío.
"""

from __future__ import annotations

from melora.interfaces.http._route_registry import walk_routes
from melora.interfaces.http.app import create_app

_FORBIDDEN_FRAGMENTS = ("break", "glass")


def _mentions_break_glass(path: str) -> bool:
    lowered = path.lower()
    return any(fragment in lowered for fragment in _FORBIDDEN_FRAGMENTS)


def test_ninguna_ruta_registrada_menciona_break_glass() -> None:
    app = create_app()

    walked = [item.path for item in walk_routes(app.routes, "")]

    # Sin esto, "ninguna ruta lo menciona" sería cierto también para un
    # recorrido que no viera ninguna.
    assert walked
    assert [path for path in walked if _mentions_break_glass(path)] == []


def test_ninguna_ruta_registrada_se_llama_break_glass() -> None:
    # El camino no es lo único que delata una ruta: su nombre y la función que la
    # atiende también acaban en trazas y en herramientas de depuración.
    names = [
        f"{getattr(item.route, 'name', '')} {getattr(item.route.endpoint, '__name__', '')}"
        for item in walk_routes(create_app().routes, "")
        if hasattr(item, "route") and hasattr(item.route, "endpoint")
    ]

    assert names
    assert [name for name in names if _mentions_break_glass(name)] == []
