"""AT-6 (M4 §3.1): toda ruta no pública depende de `require_session`.

Igual que `test_capability_declarations.py` para AT-4: una sola prueba que
solo comprobara la app real (con únicamente rutas públicas) no demostraría
que el mecanismo detecta nada -- pasaría igual si la comprobación estuviera
rota. El resto de pruebas fuerza casos donde sí debería encontrar algo (el
caso negativo que demuestra que una ruta autenticada sin proteger rompe la
build), y donde una dependencia real de `require_session` -- por parámetro,
por `dependencies=[...]` del decorador, o a través de otra dependencia
intermedia -- se acepta.

Esta comprobación no lee ningún texto ni cadena: recorre `route.dependant`,
el árbol de dependencias que FastAPI ya resolvió, y comprueba que la propia
función `require_session` aparece en él. No hay forma de "declarar" que una
ruta valida sesión sin usarla de verdad -- a diferencia de AT-4, donde una
cadena en `openapi_extra` se puede escribir sin que nada la haga cumplir.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, Depends, FastAPI
from starlette.routing import Mount, Route

from melora.interfaces.http.app import create_app
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.session_enforcement import (
    assert_all_routes_require_session,
    find_routes_without_session_guard,
)


def test_at6_the_real_app_has_no_unprotected_routes() -> None:
    """La app real de M4 solo registra rutas públicas: AT-6 no debe encontrar nada."""
    app = create_app()
    assert find_routes_without_session_guard(app) == []


def test_at6_detects_a_route_that_forgot_require_session() -> None:
    """Demuestra que AT-6 detecta el fallo: sin esto, la prueba no prueba nada.

    Igual que su equivalente de AT-4, la ruta se registra con
    `include_router` (como monta las suyas la aplicación real), no con
    `@app.get`: `include_router` no aplana las rutas incluidas.
    """
    router = APIRouter()

    @router.get("/api/v1/me/sessions")
    async def _unprotected_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = FastAPI()
    app.include_router(router)

    violations = find_routes_without_session_guard(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("GET", "/api/v1/me/sessions", "sin_sesion")
    ]

    with pytest.raises(RuntimeError, match="/api/v1/me/sessions"):
        assert_all_routes_require_session(app)


def test_at6_accepts_a_route_that_depends_on_require_session_as_a_parameter() -> None:
    """`session: AuthenticatedSession = Depends(require_session)` basta."""
    router = APIRouter()

    @router.get("/api/v1/me/sessions")
    async def _protected_route(session=Depends(require_session)) -> dict[str, str]:  # pragma: no cover
        return {}

    app = FastAPI()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []
    assert_all_routes_require_session(app)  # no debe levantar


def test_at6_accepts_a_route_declared_with_dependencies_kwarg() -> None:
    """`dependencies=[Depends(require_session)]` en el decorador también cuenta:
    no hace falta capturar el resultado como parámetro para estar protegido.
    """
    router = APIRouter()

    @router.get("/api/v1/me/sessions", dependencies=[Depends(require_session)])
    async def _protected_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = FastAPI()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []


def test_at6_accepts_a_dependency_that_itself_depends_on_require_session() -> None:
    """`require_session` llegando a través de una dependencia intermedia
    también cuenta: AT-6 recorre el árbol de dependencias entero, no solo el
    primer nivel.
    """

    async def _current_user(session=Depends(require_session)) -> object:
        return session

    router = APIRouter()

    @router.get("/api/v1/me/sessions")
    async def _protected_route(user=Depends(_current_user)) -> dict[str, str]:  # pragma: no cover
        return {}

    app = FastAPI()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []


def test_at6_a_public_endpoint_is_exempt_without_require_session() -> None:
    """Una ruta de la lista pública cerrada no necesita `require_session`."""
    router = APIRouter()

    @router.post("/api/v1/auth/login")
    async def _login() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = FastAPI()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []


def test_at6_a_starlette_route_added_by_hand_is_a_violation() -> None:
    """Una `starlette.routing.Route` colada a mano no tiene `.dependant`: no
    puede depender de nada, así que no elude AT-6.
    """

    async def _handler(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = FastAPI()
    app.router.routes.append(Route("/api/v1/leak", _handler, methods=["GET"]))

    violations = find_routes_without_session_guard(app)

    assert sorted((v.method, v.path, v.reason) for v in violations) == [
        ("GET", "/api/v1/leak", "sin_sesion"),
        ("HEAD", "/api/v1/leak", "sin_sesion"),
    ]


def test_at6_a_websocket_is_an_unconditional_violation() -> None:
    """Sin decisión de producto sobre sesión en WebSockets, se falla cerrado."""
    router = APIRouter()

    @router.websocket("/events")
    async def _events(websocket: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    violations = find_routes_without_session_guard(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("WEBSOCKET", "/api/v1/events", "sin_canal_de_declaracion")
    ]


async def _raw_asgi_app(scope: object, receive: object, send: object) -> None:  # pragma: no cover
    raise NotImplementedError


def test_at6_an_opaque_mount_is_a_violation() -> None:
    """Un `Mount` sobre ASGI crudo no se puede auditar: violación por sí mismo."""
    app = FastAPI()
    app.router.routes.append(Mount("/files", app=_raw_asgi_app))

    violations = find_routes_without_session_guard(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("MOUNT", "/files", "montaje_no_auditable")
    ]
