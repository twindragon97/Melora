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
from fastapi import FastAPI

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

    Se registra una ruta que ni declara capacidad ni figura en la lista
    pública cerrada de ADR-0011 §6, y se comprueba que la comprobación la
    señala, tanto en la función de inspección como en la que levanta error.
    """
    app = FastAPI()

    @app.get("/api/v1/library/tracks")
    async def _forgotten_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path) for v in violations] == [("GET", "/api/v1/library/tracks")]

    with pytest.raises(RuntimeError, match="/api/v1/library/tracks"):
        assert_all_routes_declare_capability(app)


def test_at4_accepts_a_route_that_declares_its_capability() -> None:
    """Con `requires_capability`, la misma ruta deja de ser una violación."""
    app = FastAPI()

    @app.get("/api/v1/library/tracks", **requires_capability("library.read"))
    async def _covered_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    assert find_routes_without_capability(app) == []
    assert_all_routes_declare_capability(app)  # no debe levantar
