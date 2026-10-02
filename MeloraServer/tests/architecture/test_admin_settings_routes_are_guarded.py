"""Las rutas del ajuste de retención **están** en el registro que recorren AT-4/6/7
y llevan las guardas que declaran.

Mismo motivo que `test_admin_audit_route_is_guarded.py`: "cero violaciones" sobre
una app donde la ruta no estuviera registrada sería un verde vacío. Aquí además se
fija lo que distingue a una operación crítica: el `PUT` lleva la guarda de
reautenticación reciente **y** la de `server.settings.manage`, y el `GET` solo la
de `server.settings.read` (leer no es crítico).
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
from melora.interfaces.http.recent_reauth import require_recent_reauth
from melora.interfaces.http.session_enforcement import find_routes_without_session_guard

_PATH = "/api/v1/admin/settings/audit-retention"
_REAUTH_PATH = "/api/v1/auth/reauth"


def _route(path: str, method: str) -> AuditedRoute:
    matches = [
        item
        for item in walk_routes(create_app().routes, "")
        if isinstance(item, AuditedRoute) and item.path == path and method in item.route.methods
    ]
    assert len(matches) == 1, f"{method} {path} no está registrada exactamente una vez"
    return matches[0]


def _direct_dependencies(item: AuditedRoute) -> list[object]:
    return [dependency.call for dependency in item.route.dependant.dependencies]


def test_el_cambio_declara_manage_y_lleva_las_dos_guardas() -> None:
    item = _route(_PATH, "PUT")

    declared = (item.route.openapi_extra or {}).get(CAPABILITY_MARKER)
    dependencies = _direct_dependencies(item)
    enforced = {declared_permission_of(call) for call in dependencies}

    assert declared == Permission.SERVER_SETTINGS_MANAGE.value
    assert Permission.SERVER_SETTINGS_MANAGE in enforced
    assert require_recent_reauth in dependencies


def test_la_guarda_de_permiso_se_resuelve_antes_que_la_de_reautenticacion() -> None:
    """El orden de la escalera (`recent_reauth.py`): quien no tiene el permiso no
    recibe la invitación a reautenticarse.
    """
    dependencies = _direct_dependencies(_route(_PATH, "PUT"))

    permission_index = next(
        index
        for index, call in enumerate(dependencies)
        if declared_permission_of(call) is Permission.SERVER_SETTINGS_MANAGE
    )
    assert permission_index < dependencies.index(require_recent_reauth)


def test_la_lectura_declara_read_y_no_exige_reautenticacion() -> None:
    item = _route(_PATH, "GET")

    declared = (item.route.openapi_extra or {}).get(CAPABILITY_MARKER)
    dependencies = _direct_dependencies(item)

    assert declared == Permission.SERVER_SETTINGS_READ.value
    assert Permission.SERVER_SETTINGS_READ in {declared_permission_of(call) for call in dependencies}
    assert require_recent_reauth not in dependencies


def test_reauth_solo_exige_sesion_y_no_declara_ningun_permiso() -> None:
    """Reautenticarse a uno mismo no es ninguno de los 25 permisos."""
    item = _route(_REAUTH_PATH, "POST")

    declared = (item.route.openapi_extra or {}).get(CAPABILITY_MARKER)

    assert declared == "session-only"
    assert {declared_permission_of(call) for call in _direct_dependencies(item)} == {None}


def test_at4_at6_y_at7_pasan_con_las_rutas_nuevas() -> None:
    app = create_app()

    assert find_routes_declaring_unenforced_permissions(app) == []
    assert find_routes_without_session_guard(app) == []
    assert find_routes_without_capability(app) == []
