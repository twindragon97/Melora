"""Recorrido compartido del árbol de rutas registradas en una `FastAPI`.

Extraído de `capability_audit.py` (AT-4) cuando `session_enforcement.py`
(AT-6, M4 §3.1) necesitó el mismo recorrido para una comprobación distinta:
"toda ruta declara capacidad" y "toda ruta no pública depende de
`require_session`" son preguntas diferentes sobre el mismo árbol, y las dos
tropiezan con los mismos casos raros (`Mount` opaco, WebSocket sin canal de
declaración, sub-app con prefijo). Tener dos recorridos que difieren en un
detalle sutil de `effective_route_contexts()` es exactamente como una de las
dos comprobaciones se queda ciega sin que nadie lo note primero.

Es API interna de FastAPI (`effective_route_contexts`), así que si una
versión futura la cambia, los tests de
`tests/architecture/test_capability_declarations.py` y
`tests/architecture/test_session_enforcement.py` fallan y avisan; sin ellos,
el cambio pasaría callado y las dos comprobaciones volverían a ser
decorativas.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Union

from starlette.routing import Host, Mount

# Método sintético para un montaje opaco (ver `OpaqueMount`): no es un método
# HTTP real ni "WEBSOCKET" (eso induce a pensar que es un WebSocket sin
# declarar, que es un defecto distinto con su propio significado).
OPAQUE_MOUNT_METHOD = "MOUNT"


@dataclass(frozen=True, slots=True)
class AuditedRoute:
    """Ruta concreta ya resuelta: `path` incluye el prefijo de todo mount atravesado."""

    path: str
    route: Any


@dataclass(frozen=True, slots=True)
class OpaqueMount:
    """Un `Mount`/`Host` del que no se puede descender: es una violación en sí mismo."""

    path: str


WalkedItem = Union[AuditedRoute, OpaqueMount]


def walk_routes(routes: object, prefix: str) -> Iterator[WalkedItem]:
    """Recorre el árbol de rutas acumulando el prefijo de cada `Mount` atravesado.

    Cada objeto se clasifica en una de tres cosas (re-auditoría de seguridad
    de AT-4, sección "Cómo rehacer el recorrido"):

    1. Contenedor: tiene `effective_route_contexts()` (el `_IncludedRouter` que
       `include_router` añade a `app.routes`; **no aplana** las rutas incluidas,
       así que mirar solo `.path`/`.routes` de primer nivel deja la
       comprobación sin ver ni una ruta de la aplicación real) o expone un
       `.routes` no vacío (`Mount`/`Host` sobre una app que sí tiene rutas). Se
       desciende sumando su `path` al prefijo acumulado.

       Para los contextos efectivos, su `.path` ya trae el prefijo de los
       routers incluidos (`include_router` anidados): lo que hace falta sumar
       aquí es solo el prefijo de los `Mount` físicos atravesados por encima,
       no reconstruir el de los routers. Un WebSocket incluido llega con
       `path=''` y la ruta real —ya con ese prefijo de router— en
       `context.starlette_route` (un `APIWebSocketRoute`): se usa ese objeto
       en su lugar, o el propio contexto se quedaría sin `path`.

    2. Montaje opaco: un `Mount`/`Host` (`starlette.routing`) cuya app no
       expone rutas —ASGI crudo, `StaticFiles`, WSGI— así que no hay nada por
       lo que descender. No se puede auditar lo que hay detrás, así que es
       una violación en sí mismo: antes, `Mount.path` normalizado a `''`
       (Starlette hace `rstrip("/")`, y un mount en `/` queda vacío) hacía que
       la guarda de "camino vacío" lo descartara en silencio, y una app ASGI
       cruda tampoco aportaba `.routes` que compensaran. El camino vacío se
       normaliza a `/`.

    3. Ruta concreta: cualquier otra cosa con camino. Su camino efectivo es
       `prefijo_acumulado + path` — sin este prefijo, una sub-app montada en
       `/admin` con una ruta interna `/healthz` se evaluaba como `/healthz` a
       secas y casaba por accidente con la lista pública cerrada.
    """
    for route in routes or ():  # type: ignore[union-attr]
        effective = getattr(route, "effective_route_contexts", None)
        if callable(effective):
            for context in effective():
                starlette_route = getattr(context, "starlette_route", None)
                concrete = starlette_route if starlette_route is not None else context
                yield AuditedRoute(path=prefix + (getattr(concrete, "path", "") or ""), route=concrete)
            continue

        nested = getattr(route, "routes", None)
        if nested:
            yield from walk_routes(nested, prefix + (getattr(route, "path", "") or ""))
            continue

        if isinstance(route, (Mount, Host)):
            mount_path = prefix + (getattr(route, "path", "") or "")
            yield OpaqueMount(path=mount_path or "/")
            continue

        path = getattr(route, "path", None)
        if not path:
            continue
        yield AuditedRoute(path=prefix + path, route=route)


def is_fastapi_infrastructure_route(route: Any) -> bool:
    """Única excepción a "todo camino no vacío debe justificarse": /docs y compañía.

    Eximida por **procedencia**, no por nombre: el endpoint de las cuatro
    rutas de documentación que FastAPI añade solo vive en
    `fastapi.applications` (`openapi`, `swagger_ui_html`,
    `swagger_ui_redirect`, `redoc_html`; verificado sobre FastAPI 0.141.1).
    Eximir por camino (`path in {"/docs", ...}`) eximiría **cualquier** objeto
    que aterrizara en uno de esos cuatro caminos, incluida una
    `Route("/docs", handler)` escrita a mano — justo la ruta de dominio que
    esta comprobación existe para cazar. Una ruta de dominio, en cambio,
    tiene el endpoint definido en el módulo de quien la escribió.
    """
    endpoint = getattr(route, "endpoint", None)
    return getattr(endpoint, "__module__", None) == "fastapi.applications"
