"""AT-4 (ADR-0010 §1.5): recorrido del registro de rutas en arranque.

Falla si alguna ruta no declara la capacidad que exige (`capability.py`) y
no está en la lista cerrada de endpoints públicos de ADR-0011 §6
(`public_endpoints.py`). Es la comprobación que sustituye a los `guards`
por capa de Litestar (ADR-0010 §1.3, punto 1): sin ella, D-05 depende de
que nadie olvide un `Depends` en una ruta nueva.

Decisión deliberada sobre WebSockets (verificado sobre FastAPI 0.141.1):
`APIWebSocketRoute` no tiene `openapi_extra` y `@router.websocket(...)` no
acepta ese kwarg, así que `requires_capability(...)` no se puede aplicar a
un WebSocket — hoy no existe canal de declaración para ellos. En vez de
inventar uno ahora (abstracción especulativa sin un segundo caso que la
justifique), un WebSocket se trata como violación incondicional de AT-4: el
primer WebSocket real (el canal de eventos de ADR-0009) debe romper esta
prueba y obligar a diseñar ese canal, no colarse en silencio.

AT-4 solo comprueba que exista una declaración, no que su valor sea una
capacidad reconocida en un catálogo cerrado ni que algo la aplique en
tiempo de petición: no hay todavía autorización real (D-05 la introduce
después). Cuando llegue, el valor deberá cruzarse contra ese catálogo y
una prueba deberá verificar que la dependencia que lo hace cumplir existe.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Union

from fastapi import FastAPI
from starlette.routing import Host, Mount

from melora.interfaces.http.capability import CAPABILITY_MARKER
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS

# Método sintético para un montaje opaco (ver `_OpaqueMount`): no es un
# método HTTP real ni "WEBSOCKET" (eso induce a pensar que es un WebSocket
# sin declarar, que es un defecto distinto con su propio `reason`).
_OPAQUE_MOUNT_METHOD = "MOUNT"


@dataclass(frozen=True, slots=True)
class UndeclaredRoute:
    """Una ruta registrada que ni declara capacidad ni es pública.

    `reason` distingue los tres motivos por los que AT-4 puede rechazar un
    objeto del árbol de rutas, porque un mensaje único ("WEBSOCKET /files")
    para un `Mount` legítimo era incomprensible y empujaba a relajar la
    comprobación en vez de extenderla (re-auditoría de seguridad, S3):

    - `sin_capacidad`: ruta HTTP normal que no declaró capacidad ni es pública.
    - `sin_canal_de_declaracion`: WebSocket (no existe canal de declaración).
    - `montaje_no_auditable`: un `Mount`/`Host` cuya app no expone rutas, así
      que no se puede descender para auditar lo que hay detrás (S1).
    """

    method: str
    path: str
    reason: str


@dataclass(frozen=True, slots=True)
class _AuditedRoute:
    """Ruta concreta ya resuelta: `path` incluye el prefijo de todo mount atravesado."""

    path: str
    route: Any


@dataclass(frozen=True, slots=True)
class _OpaqueMount:
    """Un `Mount`/`Host` del que no se puede descender: es una violación en sí mismo."""

    path: str


_WalkedItem = Union[_AuditedRoute, _OpaqueMount]


def _walk_routes(routes: object, prefix: str) -> Iterator[_WalkedItem]:
    """Recorre el árbol de rutas acumulando el prefijo de cada `Mount` atravesado.

    Cada objeto se clasifica en una de tres cosas (re-auditoría de seguridad,
    sección "Cómo rehacer el recorrido"):

    1. Contenedor: tiene `effective_route_contexts()` (el `_IncludedRouter` que
       `include_router` añade a `app.routes`; **no aplana** las rutas incluidas,
       así que mirar solo `.path`/`.routes` de primer nivel dejaba la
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
       una violación en sí mismo (S1): antes, `Mount.path` normalizado a `''`
       (Starlette hace `rstrip("/")`, y un mount en `/` queda vacío) hacía que
       la guarda de "camino vacío" lo descartara en silencio, y una app ASGI
       cruda tampoco aportaba `.routes` que compensaran. El camino vacío se
       normaliza a `/`.

    3. Ruta concreta: cualquier otra cosa con camino. Su camino efectivo es
       `prefijo_acumulado + path` — sin este prefijo, una sub-app montada en
       `/admin` con una ruta interna `/healthz` se evaluaba como `/healthz` a
       secas y casaba por accidente con la lista pública cerrada (S3).

    Es API interna de FastAPI (`effective_route_contexts`), así que si una
    versión futura la cambia, los tests de
    `tests/architecture/test_capability_declarations.py` fallan y avisan; sin
    ellos, el cambio pasaría callado y AT-4 volvería a ser decorativa.
    """
    for route in routes or ():  # type: ignore[union-attr]
        effective = getattr(route, "effective_route_contexts", None)
        if callable(effective):
            for context in effective():
                starlette_route = getattr(context, "starlette_route", None)
                concrete = starlette_route if starlette_route is not None else context
                yield _AuditedRoute(path=prefix + (getattr(concrete, "path", "") or ""), route=concrete)
            continue

        nested = getattr(route, "routes", None)
        if nested:
            yield from _walk_routes(nested, prefix + (getattr(route, "path", "") or ""))
            continue

        if isinstance(route, (Mount, Host)):
            mount_path = prefix + (getattr(route, "path", "") or "")
            yield _OpaqueMount(path=mount_path or "/")
            continue

        path = getattr(route, "path", None)
        if not path:
            continue
        yield _AuditedRoute(path=prefix + path, route=route)


def _is_fastapi_infrastructure_route(route: Any) -> bool:
    """Única excepción a "todo camino no vacío debe justificarse": /docs y compañía.

    Eximida por **procedencia**, no por nombre (re-auditoría de seguridad,
    S2): el endpoint de las cuatro rutas de documentación que FastAPI añade
    solo vive en `fastapi.applications` (`openapi`, `swagger_ui_html`,
    `swagger_ui_redirect`, `redoc_html`; verificado sobre FastAPI 0.141.1).
    Eximir por camino (`path in {"/docs", ...}`) eximía **cualquier** objeto
    que aterrizara en uno de esos cuatro caminos, incluida una
    `Route("/docs", handler)` escrita a mano — justo la ruta de dominio que
    esta comprobación existe para cazar. Una ruta de dominio, en cambio,
    tiene el endpoint definido en el módulo de quien la escribió.
    """
    endpoint = getattr(route, "endpoint", None)
    return getattr(endpoint, "__module__", None) == "fastapi.applications"


def find_routes_without_capability(app: FastAPI) -> list[UndeclaredRoute]:
    """Recorre el registro de rutas y devuelve las que incumplen D-05.

    La regla es: cualquier objeto recorrido que tenga un `path` no vacío es
    una ruta que debe justificarse (declarar capacidad o estar en
    `PUBLIC_ENDPOINTS`), y un `Mount`/`Host` del que no se puede descender es
    una violación por sí mismo (ver `_walk_routes`). No hay lista blanca de
    tipos —un `starlette.routing.Route` añadido a mano a `app.router.routes`
    también cuenta—, porque una lista blanca es justo lo que dejaba colar una
    ruta así. La única excepción por procedencia son las cuatro rutas de
    documentación que FastAPI añade sola (ver `_is_fastapi_infrastructure_route`).
    """
    violations: list[UndeclaredRoute] = []
    for walked in _walk_routes(app.routes, prefix=""):
        if isinstance(walked, _OpaqueMount):
            violations.append(
                UndeclaredRoute(
                    method=_OPAQUE_MOUNT_METHOD,
                    path=walked.path,
                    reason="montaje_no_auditable",
                )
            )
            continue

        route = walked.route
        path = walked.path
        if _is_fastapi_infrastructure_route(route):
            continue
        capability = (getattr(route, "openapi_extra", None) or {}).get(CAPABILITY_MARKER)
        if capability:
            continue

        methods = sorted(getattr(route, "methods", None) or ())
        # Un WebSocket no tiene métodos HTTP: se le exige capacidad siempre
        # (ver docstring del módulo), porque la lista pública cerrada de
        # ADR-0011 §6 solo contiene rutas HTTP.
        reason = "sin_capacidad"
        if not methods:
            methods = ["WEBSOCKET"]
            reason = "sin_canal_de_declaracion"
        for method in methods:
            if (method, path) in PUBLIC_ENDPOINTS:
                continue
            violations.append(UndeclaredRoute(method=method, path=path, reason=reason))
    return violations


def assert_all_routes_declare_capability(app: FastAPI) -> None:
    """Levanta si `find_routes_without_capability` encuentra algo.

    Pensado para llamarse desde `create_app()`, de modo que una ruta sin
    capacidad declarada rompa el arranque de la aplicación, no solo la
    prueba de arquitectura. Esta comprobación es puntual, no un invariante
    permanente: una ruta añadida a `app.routes` después de que `create_app()`
    devuelva no pasa por aquí, y un middleware que responda directamente no
    es una ruta y queda fuera por diseño.
    """
    violations = find_routes_without_capability(app)
    if not violations:
        return
    details = ", ".join(f"{v.method} {v.path} ({v.reason})" for v in violations)
    raise RuntimeError(
        "Rutas sin capacidad declarada y fuera de la lista pública cerrada "
        f"de ADR-0011 §6: {details}"
    )
