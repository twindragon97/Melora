"""Fábrica de la aplicación FastAPI.

En M1 el único router es `/healthz` (ADR-0011 §6). El resto de endpoints y
la autenticación llegan en milestones posteriores. AT-1..AT-3 (confinamiento
de importaciones) están en `tests/architecture/`; AT-4 (declaración de
capacidad por ruta) se aplica aquí mismo, al construir la aplicación, además
de en su propia prueba. AT-5 (caso de uso por módulo sin cliente HTTP) no
tiene todavía nada que ejercitar: no existen módulos de dominio hasta que
llegue el primer caso de uso real.

La comprobación de AT-4 en `create_app()` es puntual, no un invariante
permanente del proceso (re-auditoría de seguridad, S7): una ruta añadida a
`app.routes` después de que esta función devuelva no pasa por aquí, y un
middleware que responda directamente a una petición no es una ruta y queda
fuera de su alcance por diseño.
"""

from __future__ import annotations

from fastapi import FastAPI

from melora.interfaces.http.capability_audit import assert_all_routes_declare_capability
from melora.interfaces.http.routes.health import router as health_router


def create_app() -> FastAPI:
    # Sin `/docs`, `/redoc` ni `/openapi.json`: no están en la lista cerrada de
    # endpoints públicos de ADR-0011 §6, y en un servidor autohospedado
    # expuesto publicarían a cualquier anónimo el mapa completo de rutas,
    # parámetros y esquemas. Además son rutas de infraestructura, así que
    # AT-4 no las vigila: dejarlas encendidas sería superficie que crece sin
    # que nada la mire.
    app = FastAPI(title="Melora", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(health_router)
    assert_all_routes_declare_capability(app)
    return app
