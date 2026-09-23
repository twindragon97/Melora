"""Fábrica de la aplicación FastAPI.

En M1 el único router es `/healthz` (ADR-0011 §6). El resto de endpoints y
la autenticación llegan en milestones posteriores. AT-1..AT-3 (confinamiento
de importaciones) y AT-5 (caso de uso por módulo sin cliente HTTP) están en
`tests/architecture/`; AT-4 (declaración de capacidad por ruta) se aplica
aquí mismo, al construir la aplicación, además de en su propia prueba.
"""

from __future__ import annotations

from fastapi import FastAPI

from melora.interfaces.http.capability_audit import assert_all_routes_declare_capability
from melora.interfaces.http.routes.health import router as health_router


def create_app() -> FastAPI:
    app = FastAPI(title="Melora")
    app.include_router(health_router)
    assert_all_routes_declare_capability(app)
    return app
