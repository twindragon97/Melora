"""`GET /api/v1/admin/audit` **está** en el registro que recorren AT-4/6/7 y
declara y exige `audit.read`.

Es la primera ruta de producción con un permiso real, así que es la primera vez
que AT-7 tiene algo que comprobar que no sea un caso sintético. "Cero
violaciones" sobre una app donde la ruta no estuviera registrada sería el
mismo verde vacío que `test_catalog_routes_are_guarded.py` explica: por eso
aquí se la nombra, y se comprueba además que es **solo lectura**.
"""

from __future__ import annotations

from melora.identity.permissions import Permission
from melora.interfaces.http._route_registry import AuditedRoute, walk_routes
from melora.interfaces.http.app import create_app
from melora.interfaces.http.authorization import declared_permission_of
from melora.interfaces.http.capability import CAPABILITY_MARKER
from melora.interfaces.http.capability_audit import find_routes_without_capability
from melora.interfaces.http.permission_enforcement import (
    find_routes_declaring_unenforced_permissions,
)
from melora.interfaces.http.session_enforcement import find_routes_without_session_guard

_AUDIT_PATH = "/api/v1/admin/audit"


def _audit_routes() -> list[AuditedRoute]:
    return [
        item
        for item in walk_routes(create_app().routes, "")
        if isinstance(item, AuditedRoute) and item.path.startswith("/api/v1/admin/")
    ]


def test_la_ruta_de_auditoria_esta_en_el_registro_y_declara_audit_read() -> None:
    routes = _audit_routes()

    assert [item.path for item in routes] == [_AUDIT_PATH]
    declared = (routes[0].route.openapi_extra or {}).get(CAPABILITY_MARKER)
    assert declared == Permission.AUDIT_READ.value


def test_la_ruta_de_auditoria_lleva_la_guarda_de_audit_read() -> None:
    """La declaración sola no basta: la guarda tiene que estar en la ruta real."""
    (item,) = _audit_routes()

    enforced = {
        declared_permission_of(dependency.call) for dependency in item.route.dependant.dependencies
    }

    assert Permission.AUDIT_READ in enforced


def test_la_ruta_de_auditoria_es_de_solo_lectura() -> None:
    """§13.6: ni editar ni borrar entradas por la API, tampoco para el Owner."""
    methods = {method for item in _audit_routes() for method in item.route.methods}

    assert methods <= {"GET", "HEAD"}


def test_at4_at6_y_at7_pasan_con_la_primera_ruta_que_declara_un_permiso() -> None:
    app = create_app()

    assert find_routes_declaring_unenforced_permissions(app) == []
    assert find_routes_without_session_guard(app) == []
    assert find_routes_without_capability(app) == []
