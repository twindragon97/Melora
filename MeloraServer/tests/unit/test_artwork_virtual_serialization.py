"""Regla de serializacion de `V` (M27 S-live1a, spec m27-backfill-live.md 2.2, H1 + C2).

Un id v8 cuyo estado resuelto no es `available` sale con `url: null`, `expires_at: null` y
sin ticket; con `available` se firma; un id v4 no cambia.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http import track_row
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.download_artwork import sign_artwork_changed
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import media_tickets
from melora.interfaces.http.track_row import artwork_object
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner
from melora.media.artwork_states import ArtworkWireStatus
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 26, 12, 0, 0, tzinfo=timezone.utc)
_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_VIRTUAL = virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, uuid.uuid4())
_REAL = uuid.uuid4()


def _signer() -> ArtworkSigner:
    return ArtworkSigner(
        user_id=_SESSION.user_id, session_id=_SESSION.session_id, keyring=_KEYRING, now=_NOW
    )


def _ref(artwork_id: uuid.UUID, state: str) -> ArtworkRef:
    return ArtworkRef(artwork_id=artwork_id, state=state, blurhash=None, inherited="none")  # type: ignore[arg-type]


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Ids para los que se firmo un ticket, por cualquiera de los dos caminos."""
    ids: list[str] = []
    real_sign = ArtworkSigner.sign
    real_mint = media_tickets.mint_artwork_ticket

    def spy_sign(self: ArtworkSigner, artwork_id: uuid.UUID) -> tuple[str, datetime]:
        ids.append(str(artwork_id))
        return real_sign(self, artwork_id)

    def spy_mint(*args: object, **kwargs: object) -> tuple[str, datetime]:
        ids.append(str(kwargs["artwork_id"]))
        return real_mint(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ArtworkSigner, "sign", spy_sign)
    monkeypatch.setattr(media_tickets, "mint_artwork_ticket", spy_mint)
    return ids


@pytest.mark.parametrize("state", ["pending", "unavailable"])
def test_list_virtual_not_available_has_no_url_and_no_ticket(
    state: str, minted: list[str]
) -> None:
    body = artwork_object(_ref(_VIRTUAL, state), _signer())

    assert body is not None
    assert body["artwork_id"] == str(_VIRTUAL)
    assert body["url"] is None
    assert body["expires_at"] is None
    assert minted == []


def test_list_virtual_available_is_signed(minted: list[str]) -> None:
    body = artwork_object(_ref(_VIRTUAL, "available"), _signer())

    assert body is not None
    assert str(body["url"]).startswith(f"/api/v1/media/artwork/{_VIRTUAL}/")
    assert body["expires_at"] is not None
    assert minted == [str(_VIRTUAL)]


def test_list_real_pending_is_still_signed(minted: list[str]) -> None:
    body = artwork_object(_ref(_REAL, "pending"), _signer())

    assert body is not None
    assert body["url"] is not None
    assert minted == [str(_REAL)]


def test_artwork_changed_virtual_pending_emits_no_url(minted: list[str]) -> None:
    data = {
        "items": [
            {"artwork_id": str(_VIRTUAL), "state": "pending", "blurhash": None},
            {"artwork_id": str(_VIRTUAL), "state": "available", "blurhash": "abc"},
            {"artwork_id": str(_REAL), "state": "pending", "blurhash": None},
        ]
    }

    items = sign_artwork_changed(data, _signer())["items"]

    assert items[0]["url"] is None and items[0]["expires_at"] is None  # type: ignore[index]
    assert items[1]["url"] is not None  # type: ignore[index]
    assert items[2]["url"] is not None  # type: ignore[index]
    assert minted == [str(_VIRTUAL), str(_REAL)]


@dataclass
class _States:
    known: dict[uuid.UUID, ArtworkWireStatus] = field(default_factory=dict)

    async def resolve(self, artwork_ids: list[uuid.UUID]) -> dict[uuid.UUID, ArtworkWireStatus]:
        return {i: self.known[i] for i in artwork_ids if i in self.known}


async def _renew(states: _States, ids: list[uuid.UUID]) -> list[dict[str, object]]:
    app = FastAPI()
    app.include_router(
        media_tickets.build_media_tickets_router(  # type: ignore[arg-type]
            object(), states, lambda: _KEYRING, clock=lambda: _NOW
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/api/v1/media/tickets",
            json={"items": [{"kind": "artwork", "artwork_ids": [str(i) for i in ids]}]},
        )
    assert response.status_code == 200
    return response.json()["artworks"]


async def test_renewal_virtual_pending_returns_null_url_and_mints_nothing(
    minted: list[str],
) -> None:
    states = _States(known={_VIRTUAL: ArtworkWireStatus(state="pending", blurhash=None)})

    (element,) = await _renew(states, [_VIRTUAL])

    assert element["state"] == "pending"
    assert element["url"] is None and element["expires_at"] is None
    assert minted == []


async def test_renewal_virtual_unknown_is_pending_without_url(minted: list[str]) -> None:
    (element,) = await _renew(_States(), [_VIRTUAL])

    assert element["url"] is None and element["expires_at"] is None
    assert minted == []


async def test_renewal_virtual_available_and_real_pending_are_signed(
    minted: list[str],
) -> None:
    states = _States(
        known={
            _VIRTUAL: ArtworkWireStatus(state="available", blurhash="abc"),
            _REAL: ArtworkWireStatus(state="pending", blurhash=None),
        }
    )

    elements = await _renew(states, [_VIRTUAL, _REAL])

    assert all(element["url"] is not None for element in elements)
    assert minted == [str(_VIRTUAL), str(_REAL)]


def test_serialization_rule_lives_in_the_single_url_helper() -> None:
    """Los tres caminos de firma de `track_row` pasan por `artwork_url_fields`."""
    assert track_row.artwork_url_fields(_VIRTUAL, "pending", _signer()) == (None, None)
