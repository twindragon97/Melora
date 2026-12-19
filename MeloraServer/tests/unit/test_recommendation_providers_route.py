"""`GET /me/recommendation-providers`: estados de cada proveedor y forma cerrada de la respuesta."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.recommendation_providers import build_recommendation_providers_router
from melora.lastfm.gate import GateState, StopReason
from melora.listenbrainz.state_store import CapabilityHealth, failing_capabilities
from melora.personalization.graph_provider_access import GRAPH_CAPABILITIES, GraphProviderInputs, graph_inputs
from melora.personalization.recommendation_providers import with_listenbrainz_failures
from melora.platform.errors import DatabaseUnavailableError

_PATH = "/api/v1/me/recommendation-providers"
_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_OPEN_GATE = GateState(stop_reason=None, rate_limited_until=None, consecutive_rate_limits=0)
_NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
# Token inventado: si algún día se colara en la respuesta, la prueba lo vería.
_FAKE_TOKEN = "00000000-0000-4000-8000-000000000000"


def _inputs(gate: GateState = _OPEN_GATE, *, key: bool = True, reader: bool = False) -> GraphProviderInputs:
    base = graph_inputs(gate, lastfm_key_configured=key, listenbrainz_token_configured=reader)
    return replace(base, listenbrainz_reader_enabled=reader, listenbrainz_token_configured=reader)


async def _get(inputs: GraphProviderInputs | None, *, authenticated: bool = True, down: bool = False):
    async def read() -> GraphProviderInputs:
        if down:
            raise DatabaseUnavailableError("down")
        assert inputs is not None
        return inputs

    app = FastAPI()
    app.include_router(build_recommendation_providers_router(read))
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
        return await http.get(_PATH)


def _by_id(response: httpx.Response) -> dict[str, dict]:
    return {provider["id"]: provider for provider in response.json()["providers"]}


async def test_the_body_is_closed_and_carries_no_secret_or_health() -> None:
    response = await _get(_inputs(reader=True))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"providers"}
    for provider in body["providers"]:
        assert set(provider) == {"id", "state", "capabilities"}
    assert _FAKE_TOKEN not in response.text
    assert "consecutive_failures" not in response.text and "reason" not in response.text


async def test_lastfm_is_absent_without_a_key_but_listenbrainz_is_always_there() -> None:
    providers = _by_id(await _get(_inputs(key=False)))
    assert list(providers) == ["listenbrainz"]


async def test_lastfm_active_with_its_readable_capabilities() -> None:
    lastfm = _by_id(await _get(_inputs()))["lastfm"]
    assert lastfm == {"id": "lastfm", "state": "active", "capabilities": list(GRAPH_CAPABILITIES)}


async def test_lastfm_is_paused_when_the_key_needs_pro() -> None:
    gate = replace(_OPEN_GATE, pro_required_since=_NOW)
    lastfm = _by_id(await _get(_inputs(gate)))["lastfm"]
    assert (lastfm["state"], lastfm["capabilities"]) == ("paused", [])


async def test_lastfm_is_unavailable_when_the_instance_is_stopped() -> None:
    gate = replace(_OPEN_GATE, stop_reason=StopReason.INVALID_KEY)
    lastfm = _by_id(await _get(_inputs(gate)))["lastfm"]
    assert (lastfm["state"], lastfm["capabilities"]) == ("unavailable", [])


async def test_a_stop_wins_over_pro_required() -> None:
    gate = replace(_OPEN_GATE, stop_reason=StopReason.SUSPENDED, pro_required_since=_NOW)
    assert _by_id(await _get(_inputs(gate)))["lastfm"]["state"] == "unavailable"


async def test_listenbrainz_is_unavailable_while_its_reader_is_off() -> None:
    listenbrainz = _by_id(await _get(_inputs(reader=False)))["listenbrainz"]
    assert (listenbrainz["state"], listenbrainz["capabilities"]) == ("unavailable", [])


async def test_listenbrainz_active_offers_what_it_can_serve() -> None:
    listenbrainz = _by_id(await _get(_inputs(reader=True)))["listenbrainz"]
    assert listenbrainz["state"] == "active"
    assert listenbrainz["capabilities"] == list(GRAPH_CAPABILITIES)


async def test_listenbrainz_without_token_does_not_offer_artist_top_tracks() -> None:
    inputs = replace(_inputs(reader=True), listenbrainz_token_configured=False)
    listenbrainz = _by_id(await _get(inputs))["listenbrainz"]
    assert listenbrainz["state"] == "active"
    assert "artist_top_tracks" not in listenbrainz["capabilities"]


async def test_listenbrainz_with_a_sustained_failure_in_every_capability_is_paused() -> None:
    since = datetime(2026, 12, 19, 11, 0, tzinfo=UTC)
    health = [CapabilityHealth(capability, 5, since, None, "labs_unavailable") for capability in GRAPH_CAPABILITIES]
    inputs = with_listenbrainz_failures(_inputs(reader=True), failing_capabilities(health, now=_NOW))
    listenbrainz = _by_id(await _get(inputs))["listenbrainz"]
    assert (listenbrainz["state"], listenbrainz["capabilities"]) == ("paused", [])
    assert "labs_unavailable" not in str(listenbrainz)


async def test_listenbrainz_with_a_partial_failure_stays_active_without_the_failing_capability() -> None:
    inputs = with_listenbrainz_failures(_inputs(reader=True), frozenset({"similar_artists"}))
    listenbrainz = _by_id(await _get(inputs))["listenbrainz"]
    assert listenbrainz["state"] == "active"
    assert "similar_artists" not in listenbrainz["capabilities"]


async def test_without_a_session_it_is_401() -> None:
    response = await _get(_inputs(), authenticated=False)
    assert response.status_code == 401


async def test_database_down_is_503_without_a_body_of_providers() -> None:
    response = await _get(None, down=True)
    assert response.status_code == 503
    assert "providers" not in response.json()
