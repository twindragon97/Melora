"""Las rutas de M24b están en el registro de AT-4/6/7 con la protección que declara la spec §0."""

from __future__ import annotations

from fastapi.routing import APIRoute

from melora.identity.permissions import Permission
from melora.interfaces.http._route_registry import AuditedRoute, walk_routes
from melora.interfaces.http.app import create_app
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import declared_permission_of
from melora.interfaces.http.capability import CAPABILITY_MARKER, SESSION_ONLY

_LASTFM_CACHE_PATH = "/api/v1/admin/status/lastfm-cache"
_SERVER_STATS_PATH = "/api/v1/server/stats"


def _only_get_route(path: str) -> APIRoute:
    matches = [
        item
        for item in walk_routes(create_app().routes, "")
        if isinstance(item, AuditedRoute) and item.path == path and "GET" in item.route.methods
    ]
    assert len(matches) == 1
    return matches[0].route


def test_lastfm_cache_declara_y_exige_server_status_read() -> None:
    route = _only_get_route(_LASTFM_CACHE_PATH)

    declared = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
    enforced = {declared_permission_of(d.call) for d in route.dependant.dependencies}

    assert declared == Permission.SERVER_STATUS_READ.value
    assert Permission.SERVER_STATUS_READ in enforced


def test_providers_declara_y_exige_server_status_read() -> None:
    route = _only_get_route("/api/v1/admin/providers")

    declared = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
    enforced = {declared_permission_of(d.call) for d in route.dependant.dependencies}

    assert declared == Permission.SERVER_STATUS_READ.value
    assert Permission.SERVER_STATUS_READ in enforced


def test_server_stats_exige_sesion_y_ningun_permiso() -> None:
    route = _only_get_route(_SERVER_STATS_PATH)

    declared = (route.openapi_extra or {}).get(CAPABILITY_MARKER)
    calls = [d.call for d in route.dependant.dependencies]

    assert declared == SESSION_ONLY
    assert require_session in calls
    assert {declared_permission_of(call) for call in calls} == {None}
