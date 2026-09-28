"""AT-7 (M5 §5.3): la ruta que **declara** un permiso lo **exige** de verdad.

AT-4 comprueba que toda ruta declara algo. AT-6 comprueba que toda ruta no
pública depende de `require_session`. Ninguna de las dos mira si lo declarado
y lo comprobado coinciden, y esa es la grieta que esta prueba cierra: una ruta
podría declarar `users.read` y comprobar `library.read`, o no comprobar nada.

**Por qué la comprobación es por identidad y no por nombre.** La auditoría de
seguridad de M4 burló la exención de AT-4 escribiendo `__module__` en un
endpoint propio: cualquier comprobación que compare una cadena que el código
puede asignar tiene ese mismo agujero. Aquí se busca la guarda concreta que
devolvió `authorization.require_permission` -- por el objeto, no por su
nombre--, y en ese registro no se entra sin haber llamado a la función.

Cinco veces han aprobado estando ciegas las comprobaciones de arquitectura de
este proyecto, así que ésta nace con sus casos negativos.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, FastAPI

from melora.identity.permissions import Permission
from melora.interfaces.http.app import create_app
from melora.interfaces.http.authorization import require_permission
from melora.interfaces.http.capability import (
    requires_permission,
    requires_session_only,
)
from melora.interfaces.http.permission_enforcement import (
    find_routes_declaring_unenforced_permissions,
)


def _app() -> FastAPI:
    """Como la que monta `create_app`: sin rutas de documentación."""
    return FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def test_at7_la_app_real_no_declara_ningun_permiso_sin_exigirlo() -> None:
    """Hoy pasa trivialmente y hay que decirlo: **ninguna ruta de producción
    exige todavía un permiso del catálogo**. Los endpoints que lo harán son
    M24a, M24b y M24c. Esta prueba existe para que el día que aparezca el
    primero no pueda declarar una cosa y comprobar otra.
    """
    assert find_routes_declaring_unenforced_permissions(create_app()) == []


def test_at7_una_ruta_que_declara_y_exige_lo_mismo_es_correcta() -> None:
    router = APIRouter()

    @router.get("/api/v1/admin/users", **requires_permission(Permission.USERS_READ))
    async def _ok() -> dict[str, str]:  # pragma: no cover - nunca se ejecuta
        return {}

    app = _app()
    app.include_router(router)

    assert find_routes_declaring_unenforced_permissions(app) == []


def test_at7_declarar_un_permiso_y_no_comprobarlo_es_una_violacion() -> None:
    """El caso que motiva AT-7: la declaración sin la guarda.

    Se construye a mano -- pasando solo `openapi_extra` -- porque
    `requires_permission` las devuelve juntas y por el camino normal esto no
    puede ocurrir. Que no pueda ocurrir por el camino normal no es lo mismo
    que que no pueda ocurrir.
    """
    router = APIRouter()

    @router.get(
        "/api/v1/admin/users",
        openapi_extra={"x-melora-capability": Permission.USERS_READ.value},
    )
    async def _sin_guarda() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    violaciones = find_routes_declaring_unenforced_permissions(app)

    assert [(v.path, v.declared, v.reason) for v in violaciones] == [
        ("/api/v1/admin/users", "users.read", "permiso_declarado_sin_comprobar")
    ]


def test_at7_comprobar_un_permiso_distinto_del_declarado_es_una_violacion() -> None:
    """El más difícil de ver leyendo el código, y el más peligroso.

    Una ruta que dice exigir `users.read` y comprueba `library.read` deja
    entrar a cualquier Listener, y el `openapi_extra` sigue diciendo lo
    contrario a quien lo audite.
    """
    router = APIRouter()

    @router.get(
        "/api/v1/admin/users",
        openapi_extra={"x-melora-capability": Permission.USERS_READ.value},
        dependencies=[Depends(require_permission(Permission.LIBRARY_READ))],
    )
    async def _permiso_equivocado() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    violaciones = find_routes_declaring_unenforced_permissions(app)

    assert len(violaciones) == 1
    assert violaciones[0].declared == "users.read"
    assert violaciones[0].enforced == "library.read"
    assert violaciones[0].reason == "permiso_comprobado_distinto_del_declarado"


def test_at7_una_guarda_que_finge_serlo_no_cuela() -> None:
    """El intento que burló a AT-4 en M4, aplicado aquí.

    Un invocable cualquiera al que se le escribe un atributo con nombre de
    permiso **no** es una guarda. El registro se llena solo desde
    `require_permission`, así que no hay cadena que escribir para entrar en
    él.
    """

    async def _impostor() -> None:  # pragma: no cover - nunca se ejecuta
        return None

    _impostor.melora_permission = Permission.USERS_READ  # type: ignore[attr-defined]
    _impostor.__module__ = "melora.interfaces.http.authorization"

    router = APIRouter()

    @router.get(
        "/api/v1/admin/users",
        openapi_extra={"x-melora-capability": Permission.USERS_READ.value},
        dependencies=[Depends(_impostor)],
    )
    async def _ruta() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    violaciones = find_routes_declaring_unenforced_permissions(app)

    assert len(violaciones) == 1
    assert violaciones[0].reason == "permiso_declarado_sin_comprobar"


def test_at7_declarar_un_identificador_fuera_del_catalogo_es_una_violacion() -> None:
    """El vocabulario paralelo que M5 retiró, y que no debe volver.

    Hasta M4 las rutas declaraban `session.list` y compañía, nombres que no
    existen en el catálogo congelado de ADR-0006 §1. Mientras nadie
    autorizaba con ellos no hacían daño; con permisos reales, dos
    vocabularios obligan a una tabla de traducción, y una tabla de traducción
    de permisos es donde se cuelan los fallos de autorización.
    """
    router = APIRouter()

    @router.get(
        "/api/v1/admin/users",
        openapi_extra={"x-melora-capability": "session.list"},
    )
    async def _inventado() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    violaciones = find_routes_declaring_unenforced_permissions(app)

    assert [(v.declared, v.reason) for v in violaciones] == [
        ("session.list", "identificador_fuera_del_catalogo")
    ]


def test_at7_session_only_no_es_un_permiso_y_no_se_le_exige_guarda() -> None:
    """La autogestión de lo tuyo no es ninguno de los 25 permisos.

    Si AT-7 tratara `session-only` como un identificador desconocido, las
    cuatro rutas de sesión de M4 y `/me/bootstrap` serían violaciones, y el
    arreglo tentador sería inventarles un permiso -- que es exactamente lo
    que el catálogo congelado no debe crecer para acomodar.
    """
    router = APIRouter()

    @router.get("/api/v1/me/algo", **requires_session_only())
    async def _propio() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    assert find_routes_declaring_unenforced_permissions(app) == []


def test_at7_dos_rutas_en_el_mismo_camino_son_una_violacion() -> None:
    """El bypass que la auditoría de M5 demostró ejecutando.

    Se registran dos rutas en el mismo camino: la primera declara
    `session-only` y la segunda declara **y exige** `users.read`. Starlette
    despacha la primera -- gana la que se registró antes --, así que quien
    responde no comprueba ningún permiso, y la auditada es código muerto que
    sirve de coartada.

    Antes, las tres auditorías daban verde a la vez: ninguna razonaba sobre
    el par `(método, camino)`, solo ruta a ruta. Es la sexta comprobación de
    arquitectura de este proyecto que aprueba estando ciega, y la primera que
    engañaba a tres al mismo tiempo.
    """

    async def _sombra() -> dict[str, str]:  # pragma: no cover
        return {}

    async def _coartada() -> dict[str, str]:  # pragma: no cover
        return {}

    router = APIRouter()
    router.add_api_route(
        "/api/v1/admin/users", _sombra, methods=["GET"], **requires_session_only()
    )
    router.add_api_route(
        "/api/v1/admin/users",
        _coartada,
        methods=["GET"],
        **requires_permission(Permission.USERS_READ),
    )
    app = _app()
    app.include_router(router)

    violaciones = find_routes_declaring_unenforced_permissions(app)

    assert [(v.path, v.reason) for v in violaciones] == [
        ("/api/v1/admin/users", "camino_duplicado")
    ]


def test_at7_recoge_todos_los_permisos_exigidos_no_el_primero() -> None:
    """Con dos guardas, lo que importa es si el declarado está entre ellas.

    Antes se devolvía el primer permiso hallado recorriendo el árbol con una
    pila, y ese orden no es estable: la misma ruta podía reportarse como
    violación o pasar según qué rama se visitara antes.
    """
    # `requires_permission` ya aporta su propia dependencia, así que no se
    # puede pasar otra con `dependencies=` sin chocar: hay que fusionarlas a
    # mano, como aquí. Es una arista del ayudante, y conviene que quede vista
    # en una prueba en lugar de descubrirla el día que haga falta.
    kwargs = requires_permission(Permission.USERS_READ)
    dependencias = list(kwargs["dependencies"])  # type: ignore[arg-type]
    dependencias.append(Depends(require_permission(Permission.SERVER_STATUS_READ)))
    kwargs["dependencies"] = dependencias

    router = APIRouter()

    @router.get("/api/v1/admin/users", **kwargs)
    async def _dos_guardas() -> dict[str, str]:  # pragma: no cover
        return {}

    app = _app()
    app.include_router(router)

    assert find_routes_declaring_unenforced_permissions(app) == []
