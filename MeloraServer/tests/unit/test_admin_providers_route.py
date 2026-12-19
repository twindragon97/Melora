"""`GET /api/v1/admin/providers` a nivel de ruta y del lector (sin base)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.provider_status_reader import (
    SPOTIFY_FAILURE_CLASSES,
    YOUTUBE_FAILURE_CLASSES,
    BrakeReading,
    LastFailure,
    LastfmGateReading,
    ProviderStatusReading,
    read_provider_status,
)
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_providers import build_admin_providers_router

NOW = datetime(2026, 11, 12, 9, 30, 0, tzinfo=timezone.utc)
PATH = "/api/v1/admin/providers"


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _reading(**overrides: object) -> ProviderStatusReading:
    fields: dict[str, object] = {
        "youtube_last_failure": None,
        "youtube_last_success_at": None,
        "youtube_brake": None,
        "spotify_last_failure": None,
        "spotify_last_success_at": None,
        "lastfm_gate": LastfmGateReading(None, None, None),
        "lastfm_links_needing_reconnect": 0,
    }
    fields.update(overrides)
    return ProviderStatusReading(**fields)  # type: ignore[arg-type]


def _app(
    role: Role,
    reading: ProviderStatusReading | Exception,
    configured: bool = True,
    session: bool = True,
) -> FastAPI:
    async def read_status() -> ProviderStatusReading:
        if isinstance(reading, Exception):
            raise reading
        return reading

    app = FastAPI()
    app.include_router(build_admin_providers_router(read_status, lambda: configured, lambda: NOW))
    app.state.permission_store = FakePermissionStore(ROLE_PACKAGES[role])
    if session:
        authenticated = AuthenticatedSession(
            user_id=uuid.UUID(int=1),
            session_id=uuid.UUID(int=7),
            role=role.value,
            remember_device=False,
            access_token_expires_at=NOW + timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: authenticated
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return app


async def _get(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(PATH)


async def test_forma_exacta_y_orden_fijo() -> None:
    reading = _reading(
        youtube_last_failure=LastFailure("upstream_changed", NOW - timedelta(hours=1)),
        youtube_last_success_at=NOW - timedelta(minutes=5),
        youtube_brake=BrakeReading(1, NOW + timedelta(minutes=5), "rate_limited"),
        spotify_last_failure=LastFailure("provider_changed", NOW - timedelta(days=1)),
        spotify_last_success_at=NOW - timedelta(days=2),
        lastfm_gate=LastfmGateReading("invalid_key", NOW - timedelta(hours=2), NOW + timedelta(minutes=1)),
        lastfm_links_needing_reconnect=3,
    )

    response = await _get(_app(Role.ADMIN, reading))

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["providers", "listenbrainz"]
    youtube, spotify, lastfm = body["providers"]
    assert set(body["listenbrainz"]) == {"token_configured", "capabilities"}
    assert youtube == {
        "id": "youtube_music",
        "configuration": "not_required",
        "last_failure": {"class": "upstream_changed", "at": "2026-11-12T08:30:00Z"},
        "last_success_at": "2026-11-12T09:25:00Z",
        "brake": {"level": 1, "until": "2026-11-12T09:35:00Z", "reason": "rate_limited"},
    }
    assert spotify == {
        "id": "spotify_import",
        "configuration": "not_required",
        "last_failure": {"class": "provider_changed", "at": "2026-11-11T09:30:00Z"},
        "last_success_at": "2026-11-10T09:30:00Z",
    }
    assert lastfm == {
        "id": "lastfm",
        "configuration": "configured",
        "gate": {
            "stop_reason": "invalid_key",
            "stopped_at": "2026-11-12T07:30:00Z",
            "rate_limited_until": "2026-11-12T09:31:00Z",
            "pro_required_since": None,
        },
        "links_needing_reconnect": 3,
    }


async def test_compatibilidad_con_apps_instaladas_providers_solo_lleva_los_tres_conocidos() -> None:
    # Las apps instaladas rechazan la lista entera si aparece un proveedor que no conocen o sin `configuration`.
    body = (await _get(_app(Role.ADMIN, _reading()))).json()

    assert [p["id"] for p in body["providers"]] == ["youtube_music", "spotify_import", "lastfm"]
    assert all("configuration" in provider for provider in body["providers"])


async def test_pro_required_since_sale_con_fecha_y_no_toca_stop_reason_ni_el_estado() -> None:
    since = NOW - timedelta(hours=3)
    reading = _reading(lastfm_gate=LastfmGateReading(None, None, None, since))

    lastfm = (await _get(_app(Role.ADMIN, reading))).json()["providers"][2]

    assert lastfm["gate"] == {
        "stop_reason": None,
        "stopped_at": None,
        "rate_limited_until": None,
        "pro_required_since": "2026-11-12T06:30:00Z",
    }
    assert lastfm["configuration"] == "configured"
    assert set(lastfm) == {"id", "configuration", "gate", "links_needing_reconnect"}


async def test_con_el_freno_vencido_o_a_cero_brake_es_null() -> None:
    expired = _reading(youtube_brake=BrakeReading(2, NOW - timedelta(seconds=1), "bot_check"))
    idle = _reading(youtube_brake=BrakeReading(0, None, None))

    for reading in (expired, idle):
        body = (await _get(_app(Role.ADMIN, reading))).json()
        assert body["providers"][0]["brake"] is None


async def test_rate_limited_until_se_devuelve_tal_cual_aunque_haya_vencido() -> None:
    """El disyuntor sigue abierto hasta que la sonda lo pone a NULL; vencer solo da derecho a sondear."""
    expired = _reading(lastfm_gate=LastfmGateReading(None, None, NOW - timedelta(seconds=1)))
    at_now = _reading(lastfm_gate=LastfmGateReading(None, None, NOW))
    future = _reading(lastfm_gate=LastfmGateReading(None, None, NOW + timedelta(seconds=1)))

    got = [
        (await _get(_app(Role.ADMIN, reading))).json()["providers"][2]["gate"]["rate_limited_until"]
        for reading in (expired, at_now, future)
    ]

    assert got == ["2026-11-12T09:29:59Z", "2026-11-12T09:30:00Z", "2026-11-12T09:30:01Z"]


async def test_sin_datos_todo_es_null() -> None:
    body = (await _get(_app(Role.OWNER, _reading()))).json()

    youtube, spotify, lastfm = body["providers"]
    assert (youtube["last_failure"], youtube["last_success_at"], youtube["brake"]) == (None, None, None)
    assert (spotify["last_failure"], spotify["last_success_at"]) == (None, None)
    assert lastfm["gate"] == {
        "stop_reason": None,
        "stopped_at": None,
        "rate_limited_until": None,
        "pro_required_since": None,
    }


async def test_lastfm_not_configured_sin_credenciales() -> None:
    body = (await _get(_app(Role.ADMIN, _reading(), configured=False))).json()

    assert body["providers"][2]["configuration"] == "not_configured"


async def test_links_needing_reconnect_es_un_numero() -> None:
    body = (await _get(_app(Role.ADMIN, _reading(lastfm_links_needing_reconnect=2)))).json()

    count = body["providers"][2]["links_needing_reconnect"]
    assert count == 2
    assert type(count) is int


async def test_ninguna_respuesta_contiene_failure_reason_ni_ids() -> None:
    reading = _reading(
        youtube_last_failure=LastFailure("forbidden", NOW),
        spotify_last_failure=LastFailure("unavailable", NOW),
    )

    response = await _get(_app(Role.ADMIN, reading))

    def keys(node: object) -> set[str]:
        if isinstance(node, dict):
            return set(node) | {k for value in node.values() for k in keys(value)}
        if isinstance(node, list):
            return {k for value in node for k in keys(value)}
        return set()

    found = keys(response.json())
    assert "failure_reason" not in found
    assert not {key for key in found if key.endswith("_id") or key in {"user", "track", "job"}}
    assert "failure_reason" not in response.text


async def test_un_oyente_recibe_403() -> None:
    assert (await _get(_app(Role.LISTENER, _reading()))).status_code == 403


async def test_sin_sesion_recibe_401() -> None:
    assert (await _get(_app(Role.ADMIN, _reading(), session=False))).status_code == 401


async def test_base_caida_responde_503() -> None:
    response = await _get(_app(Role.ADMIN, OperationalError("x", {}, Exception("down"))))

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "providers" not in response.json()


async def test_el_200_y_el_403_van_no_store() -> None:
    ok = await _get(_app(Role.ADMIN, _reading()))
    denied = await _get(_app(Role.LISTENER, _reading()))

    assert (ok.status_code, denied.status_code) == (200, 403)
    assert ok.headers["cache-control"] == "no-store"
    assert denied.headers["cache-control"] == "no-store"


def test_las_clases_que_cuentan_excluyen_las_de_la_pista_y_las_transitorias() -> None:
    for excluded in ("not_found", "transient", "unavailable", "validation", "poison"):
        assert excluded not in YOUTUBE_FAILURE_CLASSES
    for excluded in ("not_found", "too_large", "incomplete", "interrupted"):
        assert excluded not in SPOTIFY_FAILURE_CLASSES


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def first(self) -> tuple | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[tuple]:
        return self._rows

    def scalar(self) -> object:
        return self._rows[0][0] if self._rows else None


class _FakeConnection:
    def __init__(self, executed: list[tuple[str, dict | None]]) -> None:
        self._executed = executed

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, query: object, params: dict | None = None) -> _FakeResult:
        sql = str(query)
        self._executed.append((sql, params))
        return _FakeResult([(0,)] if "count(*)" in sql else [])


class _FakeEngine:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict | None]] = []

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self.executed)


async def test_el_lector_filtra_por_estado_terminal_y_por_las_clases_que_cuentan() -> None:
    engine = _FakeEngine()

    reading = await read_provider_status(engine)  # type: ignore[arg-type]

    assert reading.lastfm_links_needing_reconnect == 0
    failures = [(sql, params) for sql, params in engine.executed if "failure_class = ANY" in sql]
    assert len(failures) == 2
    youtube, spotify = failures
    assert "FROM acquisition_job" in youtube[0] and "state = 'failed'" in youtube[0]
    assert youtube[1] == {"classes": list(YOUTUBE_FAILURE_CLASSES)}
    assert "FROM playlist_import" in spotify[0] and "state = 'failed'" in spotify[0]
    assert spotify[1] == {"classes": list(SPOTIFY_FAILURE_CLASSES)}
    successes = " ".join(sql for sql, _ in engine.executed if "max(" in sql)
    assert "state = 'available'" in successes
    assert "state = 'finished'" in successes
    statements = " ".join(sql for sql, _ in engine.executed)
    assert "FROM listenbrainz_instance_state" in statements
    assert "SELECT now()" in statements
