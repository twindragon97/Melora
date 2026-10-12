"""MediaTicket `res=audio` (ADR-0006 §9): emitir, verificar y cada motivo de rechazo.

Sin base de datos. Cada rechazo se prueba con un ticket que **sí tiene la firma
bien** salvo lo que se quiere aislar, para que una prueba solo pueda pasar por
el motivo que dice.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from melora.media import ticket as ticket_module
from melora.media.ticket import (
    AUDIO_TICKET_TTL,
    EXPIRED,
    INVALID_SIGNATURE,
    PROFILE_MISMATCH,
    RESOURCE_ID_MISMATCH,
    RESOURCE_KIND_MISMATCH,
    UNKNOWN_VERSION,
    MediaResource,
    MediaTicketClaims,
    MediaTicketRejected,
    mint_audio_ticket,
    verify_media_ticket,
)
from melora.platform.keyring import Keyring, KeyPurpose

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_OTHER_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(reversed(range(32)))})

_USER_ID = UUID("11111111-1111-1111-1111-111111111111")
_SESSION_ID = UUID("22222222-2222-2222-2222-222222222222")
_ASSET_ID = "asset-abc"
_PROFILE = "original"
_NOW = datetime(2026, 10, 12, 12, 0, 0, tzinfo=timezone.utc)


def _mint(keyring: Keyring = _KEYRING, **overrides: object) -> str:
    arguments: dict[str, object] = {
        "user_id": _USER_ID,
        "session_id": _SESSION_ID,
        "asset_id": _ASSET_ID,
        "profile": _PROFILE,
        "now": _NOW,
    }
    arguments.update(overrides)
    ticket, _ = mint_audio_ticket(keyring, **arguments)  # type: ignore[arg-type]
    return ticket


def _verify(
    ticket: str,
    *,
    keyring: Keyring = _KEYRING,
    resource: MediaResource = MediaResource.AUDIO,
    resource_id: str = _ASSET_ID,
    profile: str = _PROFILE,
    now: datetime = _NOW,
) -> object:
    return verify_media_ticket(
        keyring,
        ticket,
        expected_resource=resource,
        expected_resource_id=resource_id,
        expected_profile=profile,
        now=now,
    )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign_payload(fields: dict[str, object], keyring: Keyring = _KEYRING) -> str:
    """Un ticket con la firma correcta sobre un payload arbitrario."""
    payload = json.dumps(fields, separators=(",", ":"), sort_keys=True).encode("utf-8")
    key = keyring.derive(KeyPurpose.MEDIA)
    signature = hmac.new(key, payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def _valid_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "v": 1,
        "sub": str(_USER_ID),
        "sid": str(_SESSION_ID),
        "res": "audio",
        "rid": _ASSET_ID,
        "prf": _PROFILE,
        "exp": int((_NOW + timedelta(hours=1)).timestamp()),
        "nonce": "n",
    }
    fields.update(overrides)
    return fields


# --- emitir y verificar -----------------------------------------------------


def test_a_minted_ticket_verifies_and_carries_its_claims() -> None:
    result = _verify(_mint())

    assert result == MediaTicketClaims(
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        resource=MediaResource.AUDIO,
        resource_id=_ASSET_ID,
        profile=_PROFILE,
        expires_at=_NOW + AUDIO_TICKET_TTL,
    )


def test_the_audio_ttl_is_six_hours() -> None:
    _, expires_at = mint_audio_ticket(
        _KEYRING,
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        asset_id=_ASSET_ID,
        profile=_PROFILE,
        now=_NOW,
    )

    assert AUDIO_TICKET_TTL == timedelta(hours=6)
    assert expires_at == _NOW + timedelta(hours=6)


def test_two_tickets_for_the_same_resource_differ() -> None:
    assert _mint() != _mint()


def test_the_ticket_has_the_documented_shape() -> None:
    payload_text, separator, signature_text = _mint().partition(".")

    assert separator == "."
    assert "=" not in payload_text and "=" not in signature_text
    assert len(base64.urlsafe_b64decode(signature_text + "==")) == hashlib.sha256().digest_size


# --- firma ------------------------------------------------------------------


def test_a_ticket_signed_with_another_key_is_rejected() -> None:
    assert _verify(_mint(_OTHER_KEYRING)) == MediaTicketRejected(INVALID_SIGNATURE)


def test_a_tampered_payload_keeps_the_old_signature_and_is_rejected() -> None:
    _, _, signature_text = _mint().partition(".")
    forged_payload = json.dumps(
        _valid_fields(rid="otro-asset"), separators=(",", ":"), sort_keys=True
    ).encode("utf-8")

    forged = f"{_b64(forged_payload)}.{signature_text}"

    assert _verify(forged, resource_id="otro-asset") == MediaTicketRejected(INVALID_SIGNATURE)


@pytest.mark.parametrize(
    "malformed",
    ["", "sin-punto", ".", "a.", ".b", "!!!.???", "ñ.ñ", "a.b.c"],
)
def test_a_malformed_ticket_is_an_invalid_signature_not_an_exception(malformed: str) -> None:
    assert _verify(malformed) == MediaTicketRejected(INVALID_SIGNATURE)


def test_a_signature_with_padding_is_not_accepted_as_the_canonical_one() -> None:
    payload_text, _, signature_text = _mint().partition(".")

    assert _verify(f"{payload_text}.{signature_text}=") == MediaTicketRejected(INVALID_SIGNATURE)


def test_signatures_are_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        calls.append((left, right))
        return real(left, right)

    monkeypatch.setattr(ticket_module.hmac, "compare_digest", spy)

    _verify(_mint())

    signature_length = hashlib.sha256().digest_size
    assert any(len(left) == signature_length for left, _ in calls), (
        "la firma debe compararse con hmac.compare_digest"
    )


def test_the_signature_does_not_cover_range_so_the_same_ticket_serves_any_range() -> None:
    # La firma solo depende del payload (ADR-0006 §9.6): `verify` no recibe
    # cabeceras de rango, y el mismo ticket vale en todas las peticiones.
    ticket = _mint()

    assert _verify(ticket) == _verify(ticket)
    assert isinstance(_verify(ticket), MediaTicketClaims)


# --- caducidad --------------------------------------------------------------


def test_a_ticket_is_valid_one_second_before_it_expires() -> None:
    ticket = _mint()

    assert isinstance(
        _verify(ticket, now=_NOW + AUDIO_TICKET_TTL - timedelta(seconds=1)), MediaTicketClaims
    )


def test_a_ticket_is_expired_at_its_exp_instant() -> None:
    assert _verify(_mint(), now=_NOW + AUDIO_TICKET_TTL) == MediaTicketRejected(EXPIRED)


def test_an_expired_ticket_with_the_wrong_resource_still_says_expired() -> None:
    result = _verify(_mint(), now=_NOW + AUDIO_TICKET_TTL, resource_id="otro")

    assert result == MediaTicketRejected(EXPIRED)


# --- alcance ----------------------------------------------------------------


def test_an_artwork_ticket_is_not_valid_for_audio() -> None:
    ticket = _sign_payload(_valid_fields(res="artwork"))

    assert _verify(ticket) == MediaTicketRejected(RESOURCE_KIND_MISMATCH)


def test_a_ticket_for_one_asset_does_not_open_another() -> None:
    assert _verify(_mint(), resource_id="otro-asset") == MediaTicketRejected(RESOURCE_ID_MISMATCH)


def test_a_ticket_for_one_profile_does_not_open_another() -> None:
    assert _verify(_mint(), profile="transcoded") == MediaTicketRejected(PROFILE_MISMATCH)


# --- versión y contenido ----------------------------------------------------


def test_a_correctly_signed_ticket_of_an_unknown_version_is_rejected() -> None:
    assert _verify(_sign_payload(_valid_fields(v=2))) == MediaTicketRejected(UNKNOWN_VERSION)


@pytest.mark.parametrize(
    "fields",
    [
        {"v": 1},
        {"v": 1, "sub": "no-es-uuid", "sid": str(_SESSION_ID), "res": "audio", "rid": "a",
         "prf": "p", "exp": 1},
        {"v": 1, "sub": str(_USER_ID), "sid": str(_SESSION_ID), "res": "video", "rid": "a",
         "prf": "p", "exp": 1},
        {"v": 1, "sub": str(_USER_ID), "sid": str(_SESSION_ID), "res": "audio", "rid": "a",
         "prf": "p", "exp": "mañana"},
        {"v": 1, "sub": str(_USER_ID), "sid": str(_SESSION_ID), "res": "audio", "rid": "a",
         "prf": "p", "exp": True},
    ],
)
def test_a_signed_payload_with_missing_or_malformed_fields_is_rejected(
    fields: dict[str, object],
) -> None:
    assert _verify(_sign_payload(fields)) == MediaTicketRejected(UNKNOWN_VERSION)


def test_a_signed_payload_that_is_not_a_json_object_is_rejected() -> None:
    payload = b"[1,2,3]"
    key = _KEYRING.derive(KeyPurpose.MEDIA)
    signature = hmac.new(key, payload, hashlib.sha256).digest()

    assert _verify(f"{_b64(payload)}.{_b64(signature)}") == MediaTicketRejected(UNKNOWN_VERSION)


def test_every_rejection_code_is_distinct() -> None:
    codes = {
        ticket_module.INVALID_SIGNATURE,
        ticket_module.EXPIRED,
        ticket_module.RESOURCE_KIND_MISMATCH,
        ticket_module.RESOURCE_ID_MISMATCH,
        ticket_module.PROFILE_MISMATCH,
        ticket_module.SESSION_NOT_ALIVE,
        ticket_module.UNKNOWN_VERSION,
    }

    assert len(codes) == 7


def test_nothing_secret_reaches_the_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    ticket = _mint()

    _verify(ticket)
    _verify(ticket + "x")

    assert ticket not in caplog.text
    assert caplog.text == ""
