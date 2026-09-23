"""AT-4 (ADR-0010 §1.5): recorrido del registro de rutas en arranque.

Falla si alguna ruta no declara la capacidad que exige (`capability.py`) y
no está en la lista cerrada de endpoints públicos de ADR-0011 §6
(`public_endpoints.py`). Es la comprobación que sustituye a los `guards`
por capa de Litestar (ADR-0010 §1.3, punto 1): sin ella, D-05 depende de
que nadie olvide un `Depends` en una ruta nueva.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute, APIWebSocketRoute

from melora.interfaces.http.capability import CAPABILITY_MARKER
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS


@dataclass(frozen=True, slots=True)
class UndeclaredRoute:
    """Una ruta registrada que ni declara capacidad ni es pública."""

    method: str
    path: str


def _walk_routes(routes: object) -> Iterator[Any]:
    """Recorre el árbol de rutas con sus rutas **efectivas**.

    `include_router` **no aplana** las rutas en `app.routes`: añade un objeto
    contenedor. Mirar solo el primer nivel hacía que esta comprobación no
    examinara ni una sola ruta de la aplicación real, que se monta entera con
    `include_router`: aprobaba mientras estaba rota, que es la única forma en
    que una comprobación de seguridad hace daño de verdad.

    Del contenedor se piden sus `effective_route_contexts()`, que traen la
    ruta ya con su prefijo —lo que importa para compararla con la lista
    pública cerrada— además de métodos y metadatos. Es API interna de FastAPI,
    así que si una versión futura la cambia, los dos tests negativos de
    `tests/architecture/test_capability_declarations.py` fallan y avisan; sin
    ellos, el cambio pasaría callado y AT-4 volvería a ser decorativa.
    """
    for route in routes or ():  # type: ignore[union-attr]
        yield route
        effective = getattr(route, "effective_route_contexts", None)
        if callable(effective):
            yield from effective()
            continue
        nested = getattr(route, "routes", None)
        if nested:
            yield from _walk_routes(nested)


def find_routes_without_capability(app: FastAPI) -> list[UndeclaredRoute]:
    """Recorre el registro de rutas y devuelve las que incumplen D-05.

    Mira las rutas de dominio (`APIRoute` y `APIWebSocketRoute`). Las de
    infraestructura que FastAPI añade por su cuenta (`/docs`, `/openapi.json`,
    `/redoc`) son `Route` y no son endpoints de la API de Melora; en Melora
    además están desactivadas (`app.py`).
    """
    violations: list[UndeclaredRoute] = []
    for route in _walk_routes(app.routes):
        # Una ruta de dominio es la que trae ruta y metadatos de FastAPI: los
        # objetos `APIRoute`/`APIWebSocketRoute` y los contextos efectivos de
        # un router incluido, que exponen los mismos campos.
        is_domain_route = isinstance(route, (APIRoute, APIWebSocketRoute)) or hasattr(
            route, "openapi_extra"
        )
        if not is_domain_route or not getattr(route, "path", None):
            continue
        capability = (getattr(route, "openapi_extra", None) or {}).get(CAPABILITY_MARKER)
        if capability:
            continue
        # Un WebSocket no tiene métodos HTTP: se le exige capacidad siempre,
        # porque la lista pública cerrada de ADR-0011 §6 solo contiene rutas
        # HTTP.
        methods = sorted(getattr(route, "methods", None) or ("WEBSOCKET",))
        for method in methods:
            if (method, route.path) in PUBLIC_ENDPOINTS:
                continue
            violations.append(UndeclaredRoute(method=method, path=route.path))
    return violations


def assert_all_routes_declare_capability(app: FastAPI) -> None:
    """Levanta si `find_routes_without_capability` encuentra algo.

    Pensado para llamarse desde `create_app()`, de modo que una ruta sin
    capacidad declarada rompa el arranque de la aplicación, no solo la
    prueba de arquitectura.
    """
    violations = find_routes_without_capability(app)
    if not violations:
        return
    details = ", ".join(f"{violation.method} {violation.path}" for violation in violations)
    raise RuntimeError(
        "Rutas sin capacidad declarada y fuera de la lista pública cerrada "
        f"de ADR-0011 §6: {details}"
    )
