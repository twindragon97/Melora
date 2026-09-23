"""AT-4 (ADR-0010 §1.5): toda ruta declara capacidad o está en la lista pública cerrada.

A diferencia de AT-1..AT-3, aquí sí se importa la aplicación: AT-4 recorre
objetos `fastapi.routing.APIRoute` ya registrados en `app.routes`, no el
árbol de ficheros en disco. Hay tres pruebas porque una sola que solo
comprobara la app real de M1 (con únicamente `/healthz`, que es pública) no
demostraría que el mecanismo detecta nada: pasaría igual si la comprobación
estuviera rota.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, FastAPI

from melora.interfaces.http.app import create_app
from melora.interfaces.http.capability import requires_capability
from melora.interfaces.http.capability_audit import (
    assert_all_routes_declare_capability,
    find_routes_without_capability,
)


def test_at4_the_real_app_has_no_undeclared_routes() -> None:
    """La app de M1 solo registra /healthz, pública: AT-4 no debe encontrar nada."""
    app = create_app()
    assert find_routes_without_capability(app) == []


def test_at4_detects_a_route_that_forgot_to_declare_its_capability() -> None:
    """Demuestra que AT-4 detecta el fallo: sin esto, la prueba no prueba nada.

    La ruta se registra **con `include_router`**, que es como monta las suyas
    la aplicación real. Escrita con `@app.get` la prueba pasaba aunque la
    comprobación no mirase ni una sola ruta incluida: `include_router` no
    aplana las rutas, y el recorrido se quedaba en el primer nivel.
    """
    router = APIRouter()

    @router.get("/api/v1/library/tracks")
    async def _forgotten_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = FastAPI()
    app.include_router(router)

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path) for v in violations] == [("GET", "/api/v1/library/tracks")]

    with pytest.raises(RuntimeError, match="/api/v1/library/tracks"):
        assert_all_routes_declare_capability(app)


def test_at4_accepts_a_route_that_declares_its_capability() -> None:
    """Con `requires_capability`, la misma ruta deja de ser una violación."""
    router = APIRouter()

    @router.get("/api/v1/library/tracks", **requires_capability("library.read"))
    async def _covered_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = FastAPI()
    app.include_router(router)

    assert find_routes_without_capability(app) == []
    assert_all_routes_declare_capability(app)  # no debe levantar


def test_at4_detects_a_route_anidada_bajo_un_prefijo() -> None:
    """Un router incluido dentro de otro tampoco puede esconder una ruta."""
    inner = APIRouter()

    @inner.get("/tracks")
    async def _nested_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    outer = APIRouter(prefix="/api/v1/library")
    outer.include_router(inner)
    app = FastAPI()
    app.include_router(outer)

    assert [(v.method, v.path) for v in find_routes_without_capability(app)] == [
        ("GET", "/api/v1/library/tracks")
    ]
