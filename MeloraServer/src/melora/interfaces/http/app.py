"""Fábrica de la aplicación FastAPI.

Desde M3, los routers son `/healthz`, el handshake público
`GET /api/v1/server` (ADR-0011 §5 y §6) y `POST /api/v1/auth/login`
(`docs/specifications/m3-login.md` §3). El resto de endpoints llega en
milestones posteriores. AT-1..AT-3 (confinamiento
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

from melora.data.engine import create_app_engine
from melora.identity.login import LoginService
from melora.identity.passwords import Argon2PasswordHasher, load_password_hashing_settings
from melora.interfaces.http.capability_audit import assert_all_routes_declare_capability
from melora.interfaces.http.client_version_gate import ClientVersionGateMiddleware
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.rate_limit import RateLimitMiddleware, RateLimitRule
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.auth import build_auth_router
from melora.interfaces.http.routes.health import router as health_router
from melora.interfaces.http.routes.server import build_server_router
from melora.platform.config import Settings, load_access_token_settings, load_handshake_settings, load_settings

# ADR-0011 §6 (misma tabla, heredada de ADR-0006 §11 para el liveness):
# 60/min por IP, tanto para el handshake como para `/healthz`. Cada ruta
# limitada tiene su propia regla (login, refresh… tendrán la suya cuando
# existan); no hay una lista implícita de "todo lo público", porque cada una
# tiene un límite distinto en la tabla del ADR.
#
# El `HEALTHCHECK` del `Dockerfile` sondea `/healthz` cada 10 s (6/min),
# muy por debajo de este límite, y lo hace contra `127.0.0.1` **desde
# dentro del propio contenedor `api`**: ese origen de loopback no lo
# comparte ningún otro contenedor ni cliente externo, que llegan por la
# interfaz de red del contenedor, no por su loopback. No hay colisión de
# contador entre la sonda y tráfico real.
_HANDSHAKE_RATE_LIMIT = RateLimitRule(
    method="GET", path="/api/v1/server", limit_per_minute=60
)
_HEALTHZ_RATE_LIMIT = RateLimitRule(method="GET", path="/healthz", limit_per_minute=60)
# M3 §3.5: 5/min por IP, bloqueo duro. El límite por cuenta (10/h, retardo
# progresivo) no es un bloqueo y no encaja en `RateLimitMiddleware`
# (ventanas fijas de 60 s, `429` al superarlas): vive en
# `identity/login.py:FailedLoginTracker`, dentro de `LoginService`.
_LOGIN_RATE_LIMIT = RateLimitRule(
    method="POST", path="/api/v1/auth/login", limit_per_minute=5
)


def _build_login_service(settings: Settings) -> LoginService:
    """Construye el `LoginService` de este proceso, con su propio motor de base
    de datos (rol `melora_app`, igual que `api` en servicio) y su propio
    hasher de Argon2id (mismo semáforo de concurrencia para todo el proceso).
    """
    hasher = Argon2PasswordHasher(load_password_hashing_settings())
    access_token_settings = load_access_token_settings()
    return LoginService(
        engine=create_app_engine(settings),
        hasher=hasher,
        access_token_ttl_seconds=access_token_settings.ttl_seconds,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    # Sin `/docs`, `/redoc` ni `/openapi.json`: no están en la lista cerrada de
    # endpoints públicos de ADR-0011 §6, y en un servidor autohospedado
    # expuesto publicarían a cualquier anónimo el mapa completo de rutas,
    # parámetros y esquemas. Además son rutas de infraestructura, así que
    # AT-4 no las vigila: dejarlas encendidas sería superficie que crece sin
    # que nada la mire.
    #
    # `redirect_slashes=False` (revisión de código de M2, A6 punto 1): por
    # defecto, Starlette responde a `GET /api/v1/server/` con un `307` cuyo
    # `Location` se construye a partir del `Host` de la petición entrante, y
    # esa ruta con barra final no la cubre ninguna regla de límite de
    # peticiones (las reglas son por ruta exacta). Con esto desactivado, una
    # ruta con barra final que no coincide con ninguna registrada es un `404`
    # en `problem+json`, como cualquier otra ruta inexistente.
    app = FastAPI(
        title="Melora",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.include_router(health_router)

    # Resuelto una sola vez aquí, no en cada petición (revisión de código de
    # M2, A6 punto 2): ver el docstring de `routes/server.py:build_server_router`.
    handshake_settings = load_handshake_settings()
    app.include_router(build_server_router(handshake_settings))

    # `settings` es `None` en el único caso real (Uvicorn invoca esta
    # función con `factory=True` y sin argumentos): se resuelve leyendo el
    # entorno del proceso, igual que hace `load_handshake_settings()` más
    # arriba. Las pruebas pasan un `Settings` ya construido (por ejemplo,
    # apuntando a `melora_ci`) para no depender de qué haya en `.env`.
    login_service = _build_login_service(settings or load_settings())
    app.include_router(build_auth_router(login_service))
    # Expuesto para que las pruebas puedan cerrar el motor de base de datos
    # al terminar (`await app.state.login_service.aclose()`); ningún código
    # de producción lo lee.
    app.state.login_service = login_service

    install_error_handlers(app)
    # `Starlette.add_middleware` antepone cada llamada a la lista interna:
    # la última añadida queda más externa. Se añaden la puerta de versión y
    # el límite de peticiones primero (más internas) y las cabeceras base
    # -- `X-Request-Id` incluido -- al final (más externas), para que estas
    # envuelvan también las respuestas `429`/`426` que generan las otras
    # dos, y para que `request.state.request_id` ya exista cuando esas dos
    # construyan su cuerpo `problem+json`.
    app.add_middleware(
        ClientVersionGateMiddleware,
        minimum_client_version=handshake_settings.minimum_client_version,
    )
    app.add_middleware(
        RateLimitMiddleware,
        rules=(_HANDSHAKE_RATE_LIMIT, _HEALTHZ_RATE_LIMIT, _LOGIN_RATE_LIMIT),
    )
    app.add_middleware(ResponseHeadersMiddleware)

    assert_all_routes_declare_capability(app)
    return app
