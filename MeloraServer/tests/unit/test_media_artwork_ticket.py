"""Ticket de carátula y `authorize_artwork_request` (M27 S6a, §1.8).

El ticket y el verificador son reales; la sesión viva es el `MediaSessionLiveness`
real sobre un motor falso (para ver que `playback.use` no se exige y que la
base se consulta en cada petición). La integración contra PostgreSQL es otra pieza.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.session_validation import AuthenticatedSession, SessionRejected
from melora.interfaces.http.capability import (
    ARTWORK_TICKET,
    CAPABILITY_MARKER,
    requires_artwork_ticket_or_session,
)
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.media.artwork_ticket_authorizer import ArtworkTicketAuthorizer
from melora.media.session_liveness import MediaSessionLiveness
from melora.media.ticket import (
    ARTWORK_TICKET_TTL,
    PROFILE_MISMATCH,
    RESOURCE_ID_MISMATCH,
    RESOURCE_KIND_MISMATCH,
    MediaResource,
    MediaTicketClaims,
    MediaTicketRejected,
    mint_artwork_ticket,
    mint_audio_ticket,
    verify_media_ticket,
)
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 25, 12, 0, 0, tzinfo=timezone.utc)
_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_ARTWORK_ID = uuid.uuid4()
_OTHER_ARTWORK_ID = uuid.uuid4()


def _artwork_ticket(artwork_id: uuid.UUID = _ARTWORK_ID, now: datetime = _NOW) -> str:
    ticket, _ = mint_artwork_ticket(
        _KEYRING, user_id=_USER_ID, session_id=_SESSION_ID, artwork_id=str(artwork_id), now=now
    )
    return ticket


def _audio_ticket() -> str:
    ticket, _ = mint_audio_ticket(
        _KEYRING,
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        asset_id=str(_ARTWORK_ID),
        profile="original",
        now=_NOW,
    )
    return ticket


def _verify(ticket: str, resource: MediaResource, profile: str = "original"):
    return verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=resource,
        expected_resource_id=str(_ARTWORK_ID),
        expected_profile=profile,
        now=_NOW,
    )


# --- Emisión y verificación (Aud-C8) -------------------------------------------


def test_an_artwork_ticket_has_24h_ttl_and_the_wildcard_profile() -> None:
    ticket, expires_at = mint_artwork_ticket(
        _KEYRING,
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        artwork_id=str(_ARTWORK_ID),
        now=_NOW,
    )

    claims = _verify(ticket, MediaResource.ARTWORK)

    assert expires_at == _NOW + ARTWORK_TICKET_TTL == _NOW + timedelta(hours=24)
    assert isinstance(claims, MediaTicketClaims)
    assert claims.resource is MediaResource.ARTWORK
    assert claims.resource_id == str(_ARTWORK_ID)
    assert claims.profile == "*"


@pytest.mark.parametrize("profile", ["original", "thumb", "anything", "*"])
def test_an_artwork_ticket_opens_the_artwork_route_for_any_route_profile(profile: str) -> None:
    assert isinstance(_verify(_artwork_ticket(), MediaResource.ARTWORK, profile), MediaTicketClaims)


def test_mint_audio_ticket_rejects_the_wildcard_profile() -> None:
    with pytest.raises(ValueError):
        mint_audio_ticket(
            _KEYRING,
            user_id=_USER_ID,
            session_id=_SESSION_ID,
            asset_id=str(_ARTWORK_ID),
            profile="*",
            now=_NOW,
        )


def test_an_artwork_ticket_on_the_audio_route_is_a_resource_kind_mismatch() -> None:
    # Con `expected_profile="*"` para que solo la comprobación de `res` pueda frenarlo.
    verdict = _verify(_artwork_ticket(), MediaResource.AUDIO, profile="*")

    assert verdict == MediaTicketRejected(RESOURCE_KIND_MISMATCH)


def test_an_audio_ticket_on_the_artwork_route_is_a_resource_kind_mismatch() -> None:
    assert _verify(_audio_ticket(), MediaResource.ARTWORK) == MediaTicketRejected(
        RESOURCE_KIND_MISMATCH
    )


def test_the_wildcard_never_opens_the_audio_route_for_another_profile() -> None:
    """Un ticket de carátula con `"*"` no sirve de comodín en la ruta de audio."""
    verdict = _verify(_artwork_ticket(), MediaResource.AUDIO, profile="original")

    assert verdict == MediaTicketRejected(RESOURCE_KIND_MISMATCH)


def test_an_artwork_ticket_for_another_artwork_does_not_open_this_one() -> None:
    verdict = _verify(_artwork_ticket(_OTHER_ARTWORK_ID), MediaResource.ARTWORK)

    assert verdict == MediaTicketRejected(RESOURCE_ID_MISMATCH)


def test_the_artwork_route_does_not_accept_a_ticket_without_the_exact_wildcard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un ticket de carátula con otro `prf` (firmado, pero no emitido por nosotros) no pasa."""
    from melora.media import ticket as ticket_module

    monkeypatch.setattr(ticket_module, "ARTWORK_PROFILE", "original")
    forged, _ = mint_artwork_ticket(
        _KEYRING,
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        artwork_id=str(_ARTWORK_ID),
        now=_NOW,
    )
    monkeypatch.undo()

    assert _verify(forged, MediaResource.ARTWORK) == MediaTicketRejected(PROFILE_MISMATCH)


# --- Guarda HTTP ---------------------------------------------------------------


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "user_id": _USER_ID,
        "revoked_at": None,
        "expires_at": _NOW + timedelta(days=1),
        "status": "active",
        "role": "listener",
        "permission": None,
        "granted": None,
    }
    row.update(overrides)
    return row


class _FakeResult:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _FakeConnection:
    def __init__(self, engine: "_FakeEngine") -> None:
        self._engine = engine

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, _statement: object, _params: object = None) -> _FakeResult:
        self._engine.queries += 1
        return _FakeResult(self._engine.rows)


class _FakeEngine:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.queries = 0

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self)

    async def dispose(self) -> None:
        return None


class _FakeValidator:
    async def validate(self, access_token: str):
        if access_token == "access-token":
            return AuthenticatedSession(
                user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
            )
        return SessionRejected("auth.token_invalid")

    async def touch_last_seen(self, session_id: uuid.UUID) -> None:
        return None


class _FakePermissionStore:
    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=frozenset(), version=1)


def _app(engine: _FakeEngine) -> FastAPI:
    app = FastAPI()
    router = APIRouter()

    @router.get("/api/v1/media/artwork/{artwork_id}/{profile}", **requires_artwork_ticket_or_session())
    async def _artwork_bytes(artwork_id: str, profile: str) -> dict[str, str]:
        return {"artwork": artwork_id, "profile": profile}

    app.include_router(router)
    app.state.artwork_ticket_authorizer = ArtworkTicketAuthorizer(
        keyring_provider=lambda: _KEYRING,
        liveness=MediaSessionLiveness(engine=engine, clock=lambda: _NOW),  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )
    app.state.session_validator = _FakeValidator()
    app.state.permission_store = _FakePermissionStore()
    install_error_handlers(app)
    return app


async def _get(
    app: FastAPI,
    *,
    artwork_id: uuid.UUID = _ARTWORK_ID,
    profile: str = "p1",
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        return await client.get(
            f"/api/v1/media/artwork/{artwork_id}/{profile}", params=params, headers=headers
        )


def test_the_helper_declares_the_artwork_marker() -> None:
    assert requires_artwork_ticket_or_session()["openapi_extra"] == {
        CAPABILITY_MARKER: ARTWORK_TICKET
    }


async def test_a_valid_ticket_serves_any_profile_without_playback_use() -> None:
    """El rol `listener` sin concesiones aquí no pierde nada, pero `playback.use` no se mira:
    se comprueba con una concesión negativa explícita."""
    engine = _FakeEngine([_row(permission="playback.use", granted=False)])
    app = _app(engine)

    for profile in ("p1", "p5"):
        response = await _get(app, profile=profile, params={"ticket": _artwork_ticket()})
        assert response.status_code == 200, response.text


async def test_a_ticket_of_a_logged_out_session_is_rejected() -> None:
    engine = _FakeEngine([_row(revoked_at=_NOW - timedelta(seconds=1))])

    response = await _get(_app(engine), params={"ticket": _artwork_ticket()})

    assert response.status_code == 401
    assert response.json()["code"] == "media_ticket.session_not_alive"


async def test_the_session_is_checked_on_every_ticket_request() -> None:
    engine = _FakeEngine([_row()])
    app = _app(engine)

    await _get(app, params={"ticket": _artwork_ticket()})
    await _get(app, params={"ticket": _artwork_ticket()})
    engine.rows = [_row(revoked_at=_NOW - timedelta(seconds=1))]
    third = await _get(app, params={"ticket": _artwork_ticket()})

    assert engine.queries == 3
    assert third.status_code == 401


async def test_a_ticket_of_a_deactivated_user_is_rejected() -> None:
    engine = _FakeEngine([_row(status="disabled")])

    response = await _get(_app(engine), params={"ticket": _artwork_ticket()})

    assert response.status_code == 401
    assert response.json()["code"] == "media_ticket.session_not_alive"


async def test_a_ticket_for_another_artwork_is_rejected() -> None:
    engine = _FakeEngine([_row()])

    response = await _get(
        _app(engine), artwork_id=_OTHER_ARTWORK_ID, params={"ticket": _artwork_ticket()}
    )

    assert response.status_code == 401
    assert response.json()["code"] == RESOURCE_ID_MISMATCH


async def test_an_audio_ticket_on_the_artwork_route_is_rejected_by_kind() -> None:
    engine = _FakeEngine([_row()])

    response = await _get(_app(engine), params={"ticket": _audio_ticket()})

    assert response.status_code == 401
    assert response.json()["code"] == RESOURCE_KIND_MISMATCH
    assert engine.queries == 0


async def test_the_artwork_id_comes_from_the_path_never_from_the_query() -> None:
    engine = _FakeEngine([_row()])

    response = await _get(
        _app(engine),
        artwork_id=_OTHER_ARTWORK_ID,
        params={"ticket": _artwork_ticket(), "artwork_id": str(_ARTWORK_ID)},
    )

    assert response.status_code == 401
    assert response.json()["code"] == RESOURCE_ID_MISMATCH


async def test_a_route_without_artwork_id_or_profile_in_its_path_fails_closed() -> None:
    engine = _FakeEngine([_row()])
    app = _app(engine)
    router = APIRouter()

    @router.get("/api/v1/media/otro/{resource_id}", **requires_artwork_ticket_or_session())
    async def _other(resource_id: str) -> dict[str, str]:  # pragma: no cover
        return {}

    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get(
            f"/api/v1/media/otro/{_OTHER_ARTWORK_ID}",
            params={"ticket": _artwork_ticket(), "artwork_id": str(_ARTWORK_ID), "profile": "x"},
        )

    # Desde S7a la validación del camino va antes que la guarda y cierra primero (404);
    # la guarda sigue cerrando con RESOURCE_ID_MISMATCH si se usa sin ella.
    assert response.status_code == 404
    assert engine.queries == 0


async def test_without_ticket_a_bearer_session_serves_without_playback_use() -> None:
    engine = _FakeEngine([_row()])

    response = await _get(_app(engine), headers={"Authorization": "Bearer access-token"})

    assert response.status_code == 200
    assert engine.queries == 0


async def test_without_ticket_or_header_is_401() -> None:
    response = await _get(_app(_FakeEngine([_row()])))

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_missing"
