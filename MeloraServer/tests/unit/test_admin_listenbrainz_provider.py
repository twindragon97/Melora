"""Fila y Test de ListenBrainz en Administración. Doble HTTP y lector falso, sin red ni base."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.provider_probes import (
    LISTENBRAINZ_TEST_ARTIST_MBID,
    ProbeOutcome,
    probe_listenbrainz,
)
from melora.interfaces.http.provider_status_reader import LastfmGateReading, ProviderStatusReading
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_provider_test import (
    PROVIDER_TIMEOUT_SECONDS,
    ProviderTestLimiter,
    build_admin_provider_test_router,
)
from melora.interfaces.http.routes.admin_providers import build_admin_providers_router
from melora.listenbrainz.state_store import CapabilityHealth
from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import ListenBrainzAdapter

NOW = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
TOKEN = "00000000-0000-4000-8000-000000000000"
GRAPH_NEIGHBOUR = [{"artist_mbid": "a", "name": "Pink Floyd", "score": 10}]
TOP = [{"recording_mbid": "11111111-2222-4333-8444-555555555555", "recording_name": "Kashmir", "length": 1000}]


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _authorise(app: FastAPI) -> None:
    app.state.permission_store = FakePermissionStore(ROLE_PACKAGES[Role.ADMIN])
    authenticated = AuthenticatedSession(
        user_id=uuid.UUID(int=1),
        session_id=uuid.UUID(int=7),
        role=Role.ADMIN.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: authenticated
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)


def _health(capability: str, failures: int, since: datetime | None) -> CapabilityHealth:
    return CapabilityHealth(capability, failures, since, None, "unavailable" if failures else None)


def _reading(rows: tuple[CapabilityHealth, ...] = (), database_now: datetime | None = NOW) -> ProviderStatusReading:
    return ProviderStatusReading(
        None, None, None, None, None, LastfmGateReading(None, None, None), 0, rows, database_now
    )


async def _get_row(reading: ProviderStatusReading, token_configured: bool) -> dict:
    async def read_status() -> ProviderStatusReading:
        return reading

    app = FastAPI()
    app.include_router(
        build_admin_providers_router(
            read_status, lambda: False, lambda: NOW, is_listenbrainz_token_configured=lambda: token_configured
        )
    )
    _authorise(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get("/api/v1/admin/providers")
    assert response.status_code == 200
    body = response.json()
    assert [p["id"] for p in body["providers"]] == ["youtube_music", "spotify_import", "lastfm"]
    assert set(body["providers"][2]) == {"id", "configuration", "gate", "links_needing_reconnect"}
    return body["listenbrainz"]


async def test_fila_sin_token_y_sin_filas_de_salud() -> None:
    row = await _get_row(_reading(), token_configured=False)
    assert row == {
        "token_configured": False,
        "capabilities": [
            {"id": "similar_artists", "state": "unknown"},
            {"id": "artist_tags", "state": "unknown"},
            {"id": "artist_top_tracks", "state": "unknown"},
            {"id": "tag_tracks", "state": "unknown"},
            {"id": "track_duration", "state": "unknown"},
        ],
    }


async def test_fila_con_token_y_capacidades_fallando() -> None:
    rows = (
        _health("similar_artists", 5, NOW - timedelta(minutes=30)),  # sostenido
        _health("artist_tags", 5, NOW - timedelta(minutes=2)),  # racha corta: aún no cuenta
        _health("artist_top_tracks", 1, NOW - timedelta(hours=2)),  # pocos fallos
        _health("tag_tracks", 0, None),
    )
    row = await _get_row(_reading(rows), token_configured=True)
    assert row["token_configured"] is True
    assert {c["id"]: c["state"] for c in row["capabilities"]} == {
        "similar_artists": "failing",
        "artist_tags": "ok",
        "artist_top_tracks": "ok",
        "tag_tracks": "ok",
        "track_duration": "unknown",
    }


async def test_la_racha_se_mide_con_la_hora_de_la_base_y_no_con_la_de_python() -> None:
    since = NOW - timedelta(minutes=20)
    row = await _get_row(_reading((_health("similar_artists", 3, since),), database_now=since + timedelta(minutes=1)), True)
    assert row["capabilities"][0]["state"] == "ok"


# --- el Test --------------------------------------------------------------------------------


def _adapter(handler) -> ListenBrainzAdapter:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    return ListenBrainzAdapter(
        client=client, pacer=ServicePacer(min_interval_seconds=0.0), version="1.0.0"
    )


class Upstream:
    def __init__(self, labs: httpx.Response, top: httpx.Response | None = None) -> None:
        self.labs = labs
        self.top = top
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "labs.api.listenbrainz.org":
            return self.labs
        assert self.top is not None, "no debía llamarse a top-recordings"
        return self.top


def _ok_labs() -> httpx.Response:
    return httpx.Response(200, content=json.dumps(GRAPH_NEIGHBOUR).encode())


def _ok_top() -> httpx.Response:
    return httpx.Response(200, content=json.dumps(TOP).encode())


async def test_ok_con_token_llama_a_labs_y_a_top_con_el_mbid_fijo() -> None:
    upstream = Upstream(_ok_labs(), _ok_top())
    outcome = await probe_listenbrainz(_adapter(upstream), TOKEN)
    assert outcome == ProbeOutcome("ok", None, True)
    assert [r.url.host for r in upstream.requests] == ["labs.api.listenbrainz.org", "api.listenbrainz.org"]
    assert LISTENBRAINZ_TEST_ARTIST_MBID in str(upstream.requests[1].url)
    assert upstream.requests[1].headers["Authorization"] == f"Token {TOKEN}"
    assert "Authorization" not in upstream.requests[0].headers


@pytest.mark.parametrize("token", [None, "", "   "])
async def test_sin_token_solo_prueba_labs_y_lo_dice(token: str | None) -> None:
    upstream = Upstream(_ok_labs())
    outcome = await probe_listenbrainz(_adapter(upstream), token)
    assert outcome == ProbeOutcome("ok", None, False)
    assert [r.url.host for r in upstream.requests] == ["labs.api.listenbrainz.org"]


@pytest.mark.parametrize(
    ("labs_status", "reason"),
    [(429, "rate_limited"), (500, "labs_unavailable"), (503, "labs_unavailable"), (302, "labs_unavailable")],
)
async def test_labs_con_error_da_su_motivo_y_no_sigue(labs_status: int, reason: str) -> None:
    upstream = Upstream(httpx.Response(labs_status, headers={"Location": "https://evil.example/"}))
    outcome = await probe_listenbrainz(_adapter(upstream), TOKEN)
    assert outcome == ProbeOutcome("failed", reason, True)
    assert [r.url.host for r in upstream.requests] == ["labs.api.listenbrainz.org"]


@pytest.mark.parametrize(
    ("top_status", "reason"),
    [
        (401, "token_rejected"),
        (403, "token_rejected"),
        (429, "rate_limited"),
        (500, "labs_unavailable"),
        (503, "labs_unavailable"),
    ],
)
async def test_top_recordings_con_error_da_su_motivo(top_status: int, reason: str) -> None:
    upstream = Upstream(_ok_labs(), httpx.Response(top_status))
    outcome = await probe_listenbrainz(_adapter(upstream), TOKEN)
    assert outcome == ProbeOutcome("failed", reason, True)


async def test_una_redireccion_no_genera_segunda_peticion_ni_estado_ok() -> None:
    upstream = Upstream(_ok_labs(), httpx.Response(302, headers={"Location": "https://evil.example/steal"}))
    adapter = _adapter(upstream)
    result = await adapter.top_recordings(LISTENBRAINZ_TEST_ARTIST_MBID, token=TOKEN, limit=1)
    assert result.status.value != "ok"
    assert len(upstream.requests) == 1
    assert upstream.requests[0].url.host == "api.listenbrainz.org"


# --- la ruta del Test -------------------------------------------------------------------------


async def _post_test(probe) -> dict:
    async def read_status() -> ProviderStatusReading:
        return _reading()

    app = FastAPI()
    app.include_router(
        build_admin_provider_test_router(read_status, {"listenbrainz": probe}, lambda: False, now=lambda: NOW)
    )
    _authorise(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post("/api/v1/admin/providers/listenbrainz/test")
    assert response.status_code == 200
    return response.json()


async def test_la_ruta_devuelve_token_configured_y_nunca_el_token() -> None:
    upstream = Upstream(_ok_labs(), httpx.Response(401, content=TOKEN.encode()))

    async def probe() -> ProbeOutcome:
        return await probe_listenbrainz(_adapter(upstream), TOKEN)

    body = await _post_test(probe)
    assert body["provider"] == "listenbrainz"
    assert body["result"] == "failed"
    assert body["reason"] == "token_rejected"
    assert body["token_configured"] is True
    assert TOKEN not in json.dumps(body)


async def test_la_ruta_sin_token_dice_token_configured_false() -> None:
    async def probe() -> ProbeOutcome:
        return await probe_listenbrainz(_adapter(Upstream(_ok_labs())), None)

    body = await _post_test(probe)
    assert (body["result"], body["reason"], body["token_configured"]) == ("ok", None, False)


def _timeout_app(probe, token_configured: bool) -> FastAPI:
    async def read_status() -> ProviderStatusReading:
        return _reading()

    app = FastAPI()
    app.include_router(
        build_admin_provider_test_router(
            read_status,
            {"listenbrainz": probe},
            lambda: False,
            now=lambda: NOW,
            is_listenbrainz_token_configured=lambda: token_configured,
        )
    )
    _authorise(app)
    return app


@pytest.mark.parametrize("token_configured", [True, False])
async def test_plazo_agotado_sale_como_labs_unavailable_con_token_configured(
    monkeypatch: pytest.MonkeyPatch, token_configured: bool
) -> None:
    monkeypatch.setitem(PROVIDER_TIMEOUT_SECONDS, "listenbrainz", 0.01)

    async def probe() -> ProbeOutcome:
        await asyncio.sleep(5)
        return ProbeOutcome("ok", None, True)

    app = _timeout_app(probe, token_configured)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post("/api/v1/admin/providers/listenbrainz/test")
    body = response.json()
    assert response.status_code == 200
    assert (body["result"], body["reason"], body["token_configured"]) == (
        "failed",
        "labs_unavailable",
        token_configured,
    )
    assert TOKEN not in json.dumps(body)


async def test_excepcion_inesperada_sale_como_labs_unavailable_con_token_configured() -> None:
    async def probe() -> ProbeOutcome:
        raise RuntimeError(TOKEN)

    app = _timeout_app(probe, True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post("/api/v1/admin/providers/listenbrainz/test")
    body = response.json()
    assert response.status_code == 200
    assert (body["result"], body["reason"], body["token_configured"]) == ("failed", "labs_unavailable", True)
    assert TOKEN not in json.dumps(body)


async def test_segundo_test_con_el_primero_en_curso_queda_limitado() -> None:
    release = asyncio.Event()
    started = asyncio.Event()

    async def probe() -> ProbeOutcome:
        started.set()
        await release.wait()
        return ProbeOutcome("ok", None, True)

    app = _timeout_app(probe, True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        first = asyncio.create_task(client.post("/api/v1/admin/providers/listenbrainz/test"))
        await started.wait()
        second = await client.post("/api/v1/admin/providers/listenbrainz/test")
        release.set()
        first_response = await first
    assert second.status_code == 429
    assert second.json()["code"] == "provider_test.rate_limited"
    assert int(second.headers["Retry-After"]) >= 1
    assert TOKEN not in second.text
    assert first_response.status_code == 200
    assert first_response.json()["result"] == "ok"


def test_limitador_libera_el_en_curso_al_terminar_pero_mantiene_la_ventana() -> None:
    limiter = ProviderTestLimiter(window_seconds=60.0)
    assert limiter.try_start("listenbrainz", 0.0, 190.0) is None
    assert limiter.try_start("listenbrainz", 100.0, 190.0) == pytest.approx(90.0)
    limiter.finish("listenbrainz")
    assert limiter.try_start("listenbrainz", 100.0, 190.0) is None


async def test_otros_proveedores_no_ganan_la_clave_token_configured() -> None:
    async def probe() -> ProbeOutcome:
        return ProbeOutcome("ok", None)

    async def read_status() -> ProviderStatusReading:
        return _reading()

    app = FastAPI()
    app.include_router(build_admin_provider_test_router(read_status, {"spotify_import": probe}, lambda: False))
    _authorise(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        body = (await client.post("/api/v1/admin/providers/spotify_import/test")).json()
    assert "token_configured" not in body
