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

    2. Montaje opaco: un `Host` (siempre, ver arriba) o un `Mount` cuya app no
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
        if isinstance(route, Host):
            # `Host` direcciona por autoridad, no por camino, y no tiene
            # `.path`. Descender por su `.routes` sumaba un prefijo vacío y
            # auditaba sus rutas como si colgaran de la raíz: una sub-app con
            # `/healthz` dentro de `Host("admin.…")` casaba por accidente con
            # `PUBLIC_ENDPOINTS` y quedaba exenta. Verificado como evasión en
            # la auditoría de M4. No se puede auditar por camino algo que no
            # se direcciona por camino, así que es opaco por definición.
            yield OpaqueMount(path=f"Host({getattr(route, 'host', '?')})")
            continue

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

        if isinstance(route, Mount):
            mount_path = prefix + (getattr(route, "path", "") or "")
            yield OpaqueMount(path=mount_path or "/")
            continue

        path = getattr(route, "path", None)
        if not path:
            continue
        yield AuditedRoute(path=prefix + path, route=route)


#: Motivo con el que las tres auditorías reportan un camino servido por más
#: de una ruta.
DUPLICATE_PATH_REASON = "camino_duplicado"


def find_duplicate_routes(routes: object) -> list[tuple[str, str]]:
    """Pares `(método, camino)` servidos por **más de una** ruta.

    Es una violación por sí misma, y de las peores, porque rompe a las tres
    auditorías a la vez sin disparar ninguna. La auditoría de seguridad de M5
    lo demostró ejecutando: se registran dos rutas en el mismo camino, la
    primera declarando `session-only` y la segunda declarando y exigiendo
    `users.read`. Starlette despacha **la primera** -- gana la que se
    registró antes --, así que quien responde no comprueba ningún permiso,
    mientras AT-4, AT-6 y AT-7 auditan felizmente las dos y no ven nada malo:
    ninguna razonaba sobre el par `(método, camino)`, solo ruta a ruta.

    La ruta auditada es, literalmente, código muerto que sirve de coartada.

    Hoy no hay ningún camino duplicado en la aplicación real, y el daño
    llegaría en M24a: basta una fusión descuidada que duplique un camino
    administrativo para dejarlo abierto con las tres puertas en verde.
    """
    seen: set[tuple[str, str]] = set()
    duplicates: list[tuple[str, str]] = []
    for walked in walk_routes(routes, prefix=""):
        if not isinstance(walked, AuditedRoute):
            continue
        methods = sorted(getattr(walked.route, "methods", None) or ()) or [
            "WEBSOCKET"
        ]
        for method in methods:
            key = (method, walked.path)
            if key in seen and key not in duplicates:
                duplicates.append(key)
            seen.add(key)
    return duplicates
