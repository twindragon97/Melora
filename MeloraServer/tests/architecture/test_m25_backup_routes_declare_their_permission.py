"""Las dos rutas de copias exigen cada una su permiso, y no el del vecino.

Las pruebas de integración usan `Role.LISTENER`, que no tiene ninguno de los dos permisos, así que
sólo demuestran que alguien sin permisos queda fuera. Y no hay rol que tenga uno y no el otro (los
dos viven en el paquete Admin). Aquí se fija cuál exige cada ruta, leyendo el código.
"""

from __future__ import annotations

from fastapi.routing import APIRoute

from melora.identity.permissions import Permission
from melora.interfaces.http._route_registry import AuditedRoute, walk_routes
from melora.interfaces.http.app import create_app
from melora.interfaces.http.authorization import declared_permission_of
from melora.interfaces.http.capability import CAPABILITY_MARKER

_STATUS_PATH = "/api/v1/admin/status/backup"
_START_PATH = "/api/v1/admin/backups"
_DISMISS_PATH = "/api/v1/admin/backups/restore-notice/dismiss"


def _only_route(path: str, method: str) -> APIRoute:
    matches = [
        item
        for item in walk_routes(create_app().routes, "")
        if isinstance(item, AuditedRoute) and item.path == path and method in item.route.methods
    ]
    assert len(matches) == 1, f"se esperaba exactamente una ruta {method} {path}, hay {len(matches)}"
    return matches[0].route


def _assert_declares_and_enforces(route: APIRoute, expected: Permission) -> None:
    declared = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
    enforced = {declared_permission_of(d.call) for d in route.dependant.dependencies}

    assert declared == expected.value
    assert enforced - {None} == {expected}


def test_estado_de_copias_declara_y_exige_server_status_read() -> None:
    _assert_declares_and_enforces(_only_route(_STATUS_PATH, "GET"), Permission.SERVER_STATUS_READ)


def test_lanzar_copia_declara_y_exige_server_maintenance_run() -> None:
    _assert_declares_and_enforces(_only_route(_START_PATH, "POST"), Permission.SERVER_MAINTENANCE_RUN)


def test_descartar_el_aviso_de_restauracion_declara_y_exige_server_restore_notice_dismiss() -> None:
    _assert_declares_and_enforces(_only_route(_DISMISS_PATH, "POST"), Permission.SERVER_RESTORE_NOTICE_DISMISS)
