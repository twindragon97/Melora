"""`GET /me/integrations/lastfm` con la clave de la instancia en «Pro requerido».

El contrato es sólo aditivo: `instance.state` y la forma del resto no cambian, y `reason_code` se deriva al servir
sin tocar lo publicado.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.lastfm_models import LastFmLinkStatus
from melora.identity.permission_store import EffectivePermissions
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.lastfm_link import build_lastfm_link_router
from melora.lastfm.gate import GateState
from melora.lastfm.link_service import LastFmLinkService
from melora.lastfm.link_store import LinkRow, LinkSnapshot, PublishedReadiness
from melora.lastfm.loved_sync_status import LOVED_SYNC_NOT_STARTED, REASON_LASTFM_PRO_REQUIRED
from melora.platform.config import LastFmCredentials
from melora.platform.keyring import Keyring

_BASE = "/api/v1/me/integrations/lastfm"
_NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
_USER = uuid.uuid4()
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes([5]) * 32})
_CREDENTIALS = LastFmCredentials(api_key="APIKEY", shared_secret="SHAREDSECRET")


class _Store:
    def __init__(self, readiness: PublishedReadiness | None) -> None:
        self.readiness = readiness
        self.pro_required_seen: list[bool] = []

    async def load_snapshot(self, user_id, *, pro_required: bool = False) -> LinkSnapshot:
        self.pro_required_seen.append(pro_required)
        return LinkSnapshot(
            link=LinkRow("someone", _NOW, LastFmLinkStatus.LINKED),
            pending=None,
            readiness=self.readiness,
            loved_sync=LOVED_SYNC_NOT_STARTED,
        )


class _Gate:
    def __init__(self, pro_required: bool) -> None:
        self._since = _NOW if pro_required else None

    async def state(self) -> GateState:
        return GateState(None, None, 0, pro_required_since=self._since)


class _Permissions:
    async def load(self, user_id, role) -> EffectivePermissions:
        return EffectivePermissions(permissions=frozenset(), version=1)


def _readiness(state: str, reason_code: str) -> PublishedReadiness:
    return PublishedReadiness(state, reason_code, _NOW)


async def _get(readiness: PublishedReadiness | None, *, pro_required: bool) -> tuple[dict, _Store]:
    store = _Store(readiness)
    service = LastFmLinkService(
        store,  # type: ignore[arg-type]
        lambda: _KEYRING,
        lambda: _CREDENTIALS,
        lambda: None,
        lambda credentials, public_url: None,  # type: ignore[arg-type,return-value]
        gate=_Gate(pro_required),  # type: ignore[arg-type]
    )
    app = FastAPI()
    limiter = RefreshSessionRateLimiter(limit_per_minute=100)
    app.include_router(
        build_lastfm_link_router(service, _Permissions(), limiter, limiter)  # type: ignore[arg-type]
    )
    session = AuthenticatedSession(
        user_id=_USER, session_id=uuid.uuid4(), role="listener", remember_device=False
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get(_BASE)
    assert response.status_code == 200
    return response.json(), store


@pytest.mark.asyncio
async def test_instance_carries_pro_required_true_and_state_stays_configured():
    body, store = await _get(_readiness("insufficient", "insufficient_signals"), pro_required=True)
    assert body["instance"]["pro_required"] is True
    assert body["instance"]["state"] == "configured"
    assert set(body["instance"]) == {"state", "missing_settings", "pro_required"}
    assert store.pro_required_seen == [True]


@pytest.mark.asyncio
async def test_instance_carries_pro_required_false_without_the_notice():
    body, _ = await _get(_readiness("insufficient", "insufficient_signals"), pro_required=False)
    assert body["instance"]["pro_required"] is False
    assert body["instance"]["state"] == "configured"
    assert body["personalization"]["reason_code"] == "insufficient_signals"


@pytest.mark.asyncio
async def test_insufficient_readiness_is_served_as_lastfm_pro_required():
    body, _ = await _get(_readiness("insufficient", "insufficient_signals"), pro_required=True)
    assert body["personalization"]["state"] == "insufficient"
    assert body["personalization"]["reason_code"] == REASON_LASTFM_PRO_REQUIRED == "lastfm_pro_required"


@pytest.mark.asyncio
@pytest.mark.parametrize("state, reason", [("warming", "warming_up"), ("ready", "ready")])
async def test_other_readiness_keeps_its_published_reason(state: str, reason: str):
    body, _ = await _get(_readiness(state, reason), pro_required=True)
    assert body["personalization"]["state"] == state
    assert body["personalization"]["reason_code"] == reason


@pytest.mark.asyncio
async def test_published_readiness_object_is_not_modified_by_serving():
    published = _readiness("insufficient", "insufficient_signals")
    await _get(published, pro_required=True)
    assert (published.state, published.reason_code) == ("insufficient", "insufficient_signals")
