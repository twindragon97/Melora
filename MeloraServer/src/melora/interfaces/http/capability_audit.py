"""AT-4 (ADR-0010 §1.5): recorrido del registro de rutas en arranque.

Falla si alguna ruta no declara la capacidad que exige (`capability.py`) y
no está en la lista cerrada de endpoints públicos de ADR-0011 §6
(`public_endpoints.py`). Es la comprobación que sustituye a los `guards`
por capa de Litestar (ADR-0010 §1.3, punto 1): sin ella, D-05 depende de
que nadie olvide un `Depends` en una ruta nueva.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.routing import APIRoute

from melora.interfaces.http.capability import CAPABILITY_MARKER
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS


@dataclass(frozen=True, slots=True)
class UndeclaredRoute:
    """Una ruta registrada que ni declara capacidad ni es pública."""

    method: str
    path: str


def find_routes_without_capability(app: FastAPI) -> list[UndeclaredRoute]:
    """Recorre `app.routes` y devuelve las rutas que incumplen D-05.

    Solo mira objetos `APIRoute` (las rutas de dominio registradas con
    `@router.get/post/...`): las rutas de infraestructura que FastAPI añade
    por su cuenta (`/docs`, `/openapi.json`, `/redoc`) son `Route`, no
    `APIRoute`, y no son endpoints de la API de Melora.
    """
    violations: list[UndeclaredRoute] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        capability = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
        if capability:
            continue
        for method in sorted(route.methods or ()):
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
