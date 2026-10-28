"""La ruta de espacio libre (M16 S3) **está** en el registro de AT-4/6/7 y declara `server.status.read`."""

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

_PATH = "/api/v1/admin/status/storage"


def test_la_ruta_declara_y_exige_server_status_read() -> None:
    matches = [
        item
        for item in walk_routes(create_app().routes, "")
        if isinstance(item, AuditedRoute) and item.path == _PATH and "GET" in item.route.methods
    ]
    assert len(matches) == 1
    route = matches[0].route

    declared = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
    enforced = {declared_permission_of(d.call) for d in route.dependant.dependencies}

    assert declared == Permission.SERVER_STATUS_READ.value
    assert Permission.SERVER_STATUS_READ in enforced


def test_at4_at6_y_at7_pasan_con_la_ruta_nueva() -> None:
    app = create_app()

    assert find_routes_declaring_unenforced_permissions(app) == []
    assert find_routes_without_session_guard(app) == []
    assert find_routes_without_capability(app) == []
