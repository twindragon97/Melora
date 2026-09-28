"""AT-4 (ADR-0010 §1.5): toda ruta declara capacidad o está en la lista pública cerrada.

A diferencia de AT-1..AT-3, aquí sí se importa la aplicación: AT-4 recorre
objetos `fastapi.routing.APIRoute` ya registrados en `app.routes`, no el
árbol de ficheros en disco. Una sola prueba que solo comprobara la app real
de M1 (con únicamente `/healthz`, que es pública) no demostraría que el
mecanismo detecta nada: pasaría igual si la comprobación estuviera rota. El
resto de pruebas fuerza casos donde sí debería encontrar algo, o donde una
excepción legítima no debe convertirse en un agujero.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from starlette.routing import Host, Mount, Route
from starlette.staticfiles import StaticFiles

from melora.interfaces.http.app import create_app
from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.capability_audit import (
    assert_all_routes_declare_capability,
    find_routes_without_capability,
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

    app = _app()
    app.include_router(router)

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path) for v in violations] == [("GET", "/api/v1/library/tracks")]

    with pytest.raises(RuntimeError, match="/api/v1/library/tracks"):
        assert_all_routes_declare_capability(app)


def test_at4_accepts_a_route_that_declares_its_capability() -> None:
    """Con `requires_permission`, la misma ruta deja de ser una violación.

    Desde M5 la declaración es un identificador del catálogo congelado
    (ADR-0006 §1) y no una cadena inventada, y viene acompañada de la
    dependencia que lo exige: salen de la misma llamada.
    """
    router = APIRouter()

    @router.get(
        "/api/v1/library/tracks", **requires_permission(Permission.LIBRARY_READ)
    )
    async def _covered_route() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = _app()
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
    app = _app()
    app.include_router(outer)

    assert [(v.method, v.path) for v in find_routes_without_capability(app)] == [
        ("GET", "/api/v1/library/tracks")
    ]


def test_at4_websocket_incluido_con_include_router_es_violacion() -> None:
    """F1: un WebSocket montado con `include_router` no tiene canal de declaración.

    `effective_route_contexts()` devuelve para él un contexto sin `path` ni
    `methods`, con la ruta real (ya con prefijo) en `starlette_route`. Antes
    de F1, la guarda de `path` vacío lo descartaba sin más: AT-4 no veía el
    primer WebSocket real de la aplicación (el canal de eventos de
    ADR-0009).
    """
    router = APIRouter()

    @router.websocket("/events")
    async def _events(websocket: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
    app.include_router(router, prefix="/api/v1")

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path) for v in violations] == [("WEBSOCKET", "/api/v1/events")]


def test_at4_ruta_starlette_añadida_a_mano_es_violacion() -> None:
    """F2: una `starlette.routing.Route` colada en `app.router.routes` no elude AT-4.

    Antes de F2, la comprobación solo miraba `APIRoute`/`APIWebSocketRoute`
    (o algo con `openapi_extra`): una `Route` de Starlette pura no es
    ninguna de las dos y se colaba sin declarar nada.
    """

    async def _handler(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
    app.router.routes.append(Route("/api/v1/leak", _handler, methods=["GET"]))

    violations = find_routes_without_capability(app)

    # Starlette añade `HEAD` automáticamente a toda ruta con `GET`.
    assert sorted((v.method, v.path) for v in violations) == [
        ("GET", "/api/v1/leak"),
        ("HEAD", "/api/v1/leak"),
    ]


def test_at4_activar_la_documentacion_de_fastapi_es_una_violacion() -> None:
    """Lo contrario de lo que esta prueba afirmaba hasta la auditoría de M4.

    Antes había una exención para las cuatro rutas que FastAPI añade sola,
    decidida comparando `endpoint.__module__` con `"fastapi.applications"`.
    La auditoría la burló asignando esa cadena a un endpoint propio
    (`__module__` se puede escribir), y además la exención no eximía nada,
    porque `create_app` desactiva la documentación. Se retiró entera.

    La consecuencia es ésta: si alguien reactiva `/docs`, AT-4 lo marca. No es
    un defecto de la comprobación, es la decisión -- publicar el esquema de la
    API se decide a mano, no se hereda de un `default` de FastAPI.
    """
    app = FastAPI()  # constructor desnudo: trae /docs, /redoc y /openapi.json

    paths = {v.path for v in find_routes_without_capability(app)}

    assert {"/docs", "/redoc", "/openapi.json"} <= paths


def test_at4_no_se_puede_fingir_procedencia_de_fastapi_escribiendo_module() -> None:
    """Regresión del bypass verificado en la auditoría de M4.

    `__module__` es una cadena mutable. Mientras la exención lo consultara,
    dos líneas convertían una ruta de dominio en "infraestructura de FastAPI"
    y la sacaban del alcance de la comprobación sin que nada se pusiera rojo.
    """

    async def _leak() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    _leak.__module__ = "fastapi.applications"

    app = _app()
    app.add_api_route("/api/v1/me/leak", _leak, methods=["GET"])

    assert [(v.method, v.path, v.reason) for v in find_routes_without_capability(app)] == [
        ("GET", "/api/v1/me/leak", "sin_capacidad")
    ]


def test_at4_un_host_es_montaje_no_auditable() -> None:
    """Regresión del segundo bypass de la auditoría de M4.

    `Host` direcciona por autoridad y no tiene `.path`. Al descender por sus
    rutas, el prefijo acumulado quedaba vacío y una sub-app con `/healthz`
    dentro se auditaba como si colgara de la raíz, casando con la lista
    pública cerrada. Auditar por camino algo que no se direcciona por camino
    no tiene sentido: es opaco.
    """
    sub = _app()

    @sub.get("/healthz")
    async def _healthz() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = _app()
    app.router.routes.append(Host("admin.melora.local", app=sub))

    assert [(v.method, v.path, v.reason) for v in find_routes_without_capability(app)] == [
        ("MOUNT", "Host(admin.melora.local)", "montaje_no_auditable")
    ]


async def _raw_asgi_app(scope: object, receive: object, send: object) -> None:  # pragma: no cover - nunca se ejecuta
    raise NotImplementedError


def test_at4_un_mount_en_la_raiz_sobre_asgi_crudo_es_montaje_no_auditable() -> None:
    """S1: `Mount("/", app=<ASGI crudo>)` no puede eludir AT-4.

    Starlette normaliza `Mount.path` con `rstrip("/")`, así que un montaje en
    `/` queda con `path == ''`. Antes, la guarda `if not path: continue` lo
    descartaba en silencio, y como una app ASGI cruda no expone `.routes`,
    tampoco había hijos que compensaran: `find_routes_without_capability`
    devolvía `[]` con el montaje sirviendo tráfico sin ninguna capacidad
    declarada.
    """
    app = _app()
    app.router.routes.append(Mount("/", app=_raw_asgi_app))

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("MOUNT", "/", "montaje_no_auditable")
    ]


def test_at4_un_mount_sobre_staticfiles_es_montaje_no_auditable(tmp_path: Path) -> None:
    """S1: `StaticFiles` tampoco expone `.routes`, así que tampoco se puede auditar."""
    app = _app()
    app.router.routes.append(Mount("/files", app=StaticFiles(directory=str(tmp_path))))

    violations = find_routes_without_capability(app)

    assert [(v.method, v.path, v.reason) for v in violations] == [
        ("MOUNT", "/files", "montaje_no_auditable")
    ]


def test_at4_una_ruta_docs_escrita_a_mano_es_violacion() -> None:
    """S2: aterrizar en `/docs` no exime de nada.

    Contra la implementación que eximía **por camino**, esta prueba falla: una
    `Route("/docs", handler)` escrita a mano caía en uno de los cuatro caminos
    eximidos y se colaba sin declarar capacidad. Sigue siendo pertinente con
    la exención ya retirada, porque fija que el criterio no puede volver a ser
    el camino.
    """

    async def _handwritten_docs(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
    app.router.routes.append(Route("/docs", _handwritten_docs, methods=["GET"]))

    violations = find_routes_without_capability(app)

    assert sorted((v.method, v.path, v.reason) for v in violations) == [
        ("GET", "/docs", "sin_capacidad"),
        ("HEAD", "/docs", "sin_capacidad"),
    ]


def test_at4_una_subapp_montada_se_evalua_con_el_prefijo_del_mount() -> None:
    """S3: una ruta interna `/healthz` de una sub-app montada en `/admin` se
    sirve de verdad en `/admin/healthz`, y esa ruta no está en la lista
    pública cerrada (solo `/healthz` a secas lo está).
    """

    async def _handler(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
    app.router.routes.append(
        Mount("/admin", routes=[Route("/healthz", _handler, methods=["GET"])])
    )

    violations = find_routes_without_capability(app)

    assert sorted((v.method, v.path, v.reason) for v in violations) == [
        ("GET", "/admin/healthz", "sin_capacidad"),
        ("HEAD", "/admin/healthz", "sin_capacidad"),
    ]


def test_at4_una_subapp_montada_cuyo_camino_completo_es_publico_no_es_violacion() -> None:
    """El prefijo del `Mount` se compone bien en los dos sentidos: una ruta
    interna que, con el prefijo del montaje, cae en `PUBLIC_ENDPOINTS` no
    debe reportarse.

    Usa `POST` (no `GET`) a propósito: Starlette añade `HEAD` en automático a
    toda ruta con `GET`, y `("HEAD", "/api/v1/auth/login")` no está en la
    lista pública, lo que convertiría esta prueba en un falso negativo de
    otro defecto distinto al que se quiere fijar aquí.
    """

    async def _handler(request: object) -> None:  # pragma: no cover - nunca se ejecuta
        raise NotImplementedError

    app = _app()
    app.router.routes.append(
        Mount("/api/v1", routes=[Route("/auth/login", _handler, methods=["POST"])])
    )

    assert find_routes_without_capability(app) == []
