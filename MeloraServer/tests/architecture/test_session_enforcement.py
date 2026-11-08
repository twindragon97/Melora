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
from starlette.routing import Host, Mount, Route

from melora.interfaces.http.app import create_app
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.session_enforcement import (
    assert_all_routes_require_session,
    find_routes_without_session_guard,
)



def _app() -> FastAPI:
    """Una `FastAPI` como la que monta `create_app`: **sin** rutas de documentación.

    Importa que el andamiaje se parezca a producción. `FastAPI()` a secas trae
    `/docs`, `/redoc` y `/openapi.json`; `create_app` las desactiva. Mientras
    las pruebas usaron el constructor desnudo, la comprobación tuvo que cargar
    una exención para esas cuatro rutas -- y esa exención, que no eximía nada
    en la app real, fue justo por donde la auditoría de M4 la burló. El
    andamiaje se adapta a producción, no al revés.
    """
    return FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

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

    app = _app()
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

    app = _app()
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

    app = _app()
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

    app = _app()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []


def test_at6_a_public_endpoint_is_exempt_without_require_session() -> None:
    """Una ruta de la lista pública cerrada no necesita `require_session`."""
    router = APIRouter()

    @router.post("/api/v1/auth/login")
    async def _login() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = _app()
    app.include_router(router)

    assert find_routes_without_session_guard(app) == []


def test_at6_a_starlette_route_added_by_hand_is_a_violation() -> None:
    """Una `starlette.routing.Route` colada a mano no tiene `.dependant`: no
    puede depender de nada, así que no elude AT-6.
    """

    async def _handler(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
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

    app = _app()
    app.include_router(router, prefix="/api/v1")

    violations = find_routes_without_session_guard(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("WEBSOCKET", "/api/v1/events", "sin_canal_de_declaracion")
    ]


async def _raw_asgi_app(scope: object, receive: object, send: object) -> None:  # pragma: no cover
    raise NotImplementedError


def test_at6_an_opaque_mount_is_a_violation() -> None:
    """Un `Mount` sobre ASGI crudo no se puede auditar: violación por sí mismo."""
    app = _app()
    app.router.routes.append(Mount("/files", app=_raw_asgi_app))

    violations = find_routes_without_session_guard(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("MOUNT", "/files", "montaje_no_auditable")
    ]


def test_at6_no_se_puede_fingir_procedencia_de_fastapi_escribiendo_module() -> None:
    """Regresión del bypass verificado en la auditoría de seguridad de M4.

    AT-6 heredaba de AT-4 una exención para las rutas de documentación que
    comparaba `endpoint.__module__` con `"fastapi.applications"`. Como
    `__module__` se puede escribir, una ruta autenticada quedaba fuera del
    alcance de la comprobación con una sola asignación. La exención se retiró
    de las dos comprobaciones; esto lo fija por el lado de AT-6, que es la que
    protege credenciales.
    """

    async def _leak() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    _leak.__module__ = "fastapi.applications"

    app = _app()
    app.add_api_route("/api/v1/me/leak", _leak, methods=["GET"])

    assert [(v.method, v.path, v.reason) for v in find_routes_without_session_guard(app)] == [
        ("GET", "/api/v1/me/leak", "sin_sesion")
    ]


def test_at6_un_host_es_montaje_no_auditable() -> None:
    """Regresión del segundo bypass: `Host` no se direcciona por camino.

    Sus rutas se auditaban con el prefijo vacío, así que una sub-app con un
    camino de la lista pública cerrada quedaba exenta aunque se sirviera bajo
    otra autoridad.
    """
    sub = _app()

    @sub.get("/healthz")
    async def _healthz() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = _app()
    app.router.routes.append(Host("admin.melora.local", app=sub))

    assert [(v.method, v.path, v.reason) for v in find_routes_without_session_guard(app)] == [
        ("MOUNT", "Host(admin.melora.local)", "montaje_no_auditable")
    ]


def test_la_lista_publica_contiene_solo_endpoints_que_existen() -> None:
    """Fija el conjunto exacto, y por qué es corto.

    AT-4 y AT-6 eximen **por pertenencia** a esta lista. Tres caminos que aún
    no existen estuvieron ahí por adelantado, copiados del ADR: el día que
    alguien registrara una ruta en cualquiera de ellos habría quedado exenta
    de declarar capacidad y de exigir sesión, sin que nadie lo decidiera y
    sin que ninguna comprobación protestara.

    Esta prueba no comprueba una lista bonita: comprueba que "deniega por
    defecto" sea cierto. Cada entrada nueva obliga a pasar por aquí, que es
    donde alguien tiene que decidir si de verdad debe ser pública.
    """
    assert PUBLIC_ENDPOINTS == frozenset(
        {
            ("GET", "/api/v1/server"),
            ("POST", "/api/v1/auth/login"),
            ("POST", "/api/v1/auth/refresh"),
            ("GET", "/healthz"),
            ("GET", "/api/v1/integrations/lastfm/callback"),
            ("POST", "/api/v1/invitations/preview"),
            ("POST", "/api/v1/auth/register"),
            ("GET", "/invite/{code}"),
            ("POST", "/api/v1/auth/credential-reset/redeem"),
            ("GET", "/reset"),
        }
    )


def test_at6_acepta_la_guarda_de_ticket_solo_si_la_ruta_declara_media_ticket() -> None:
    """La ruta de audio no puede depender de `require_session` (el ticket va en la URL).

    La guarda de ticket la sustituye únicamente cuando la ruta declara
    `MEDIA_TICKET`; usarla sin declararlo, o declararlo sin la guarda, sigue
    siendo una violación.
    """
    from melora.interfaces.http.capability import CAPABILITY_MARKER, MEDIA_TICKET
    from melora.interfaces.http.media_authorization import authorize_audio_request

    router = APIRouter()
    router.add_api_route(
        "/api/v1/ok", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: MEDIA_TICKET},
        dependencies=[Depends(authorize_audio_request)],
    )
    router.add_api_route(
        "/api/v1/guarda-sin-declarar", lambda: None, methods=["GET"],
        dependencies=[Depends(authorize_audio_request)],
    )
    router.add_api_route(
        "/api/v1/declarada-sin-guarda", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: MEDIA_TICKET},
    )
    app = _app()
    app.include_router(router)

    flagged = {violation.path for violation in find_routes_without_session_guard(app)}

    assert flagged == {"/api/v1/guarda-sin-declarar", "/api/v1/declarada-sin-guarda"}


def test_at6_empareja_cada_guarda_de_ticket_con_su_propia_declaracion() -> None:
    """AT-6 es un conjunto de guardas (M27 §1.8), no una identidad.

    La de carátula pasa con `ARTWORK_TICKET`; cruzar guarda y declaración, en
    cualquier sentido, o usarla sin declarar, es violación.
    """
    from melora.interfaces.http.capability import (
        ARTWORK_TICKET,
        CAPABILITY_MARKER,
        MEDIA_TICKET,
    )
    from melora.interfaces.http.media_authorization import (
        authorize_artwork_request,
        authorize_audio_request,
    )

    router = APIRouter()
    router.add_api_route(
        "/api/v1/car-ok", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: ARTWORK_TICKET},
        dependencies=[Depends(authorize_artwork_request)],
    )
    router.add_api_route(
        "/api/v1/car-con-audio", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: MEDIA_TICKET},
        dependencies=[Depends(authorize_artwork_request)],
    )
    router.add_api_route(
        "/api/v1/audio-con-car", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: ARTWORK_TICKET},
        dependencies=[Depends(authorize_audio_request)],
    )
    router.add_api_route(
        "/api/v1/car-sin-declarar", lambda: None, methods=["GET"],
        dependencies=[Depends(authorize_artwork_request)],
    )
    router.add_api_route(
        "/api/v1/car-declarada-sin-guarda", lambda: None, methods=["GET"],
        openapi_extra={CAPABILITY_MARKER: ARTWORK_TICKET},
    )
    app = _app()
    app.include_router(router)

    flagged = {violation.path for violation in find_routes_without_session_guard(app)}

    assert flagged == {
        "/api/v1/car-con-audio",
        "/api/v1/audio-con-car",
        "/api/v1/car-sin-declarar",
        "/api/v1/car-declarada-sin-guarda",
    }
