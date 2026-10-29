"""U-E: cifrado AEAD de campos (ADR-0033 §2)."""

from __future__ import annotations

import dataclasses

import pytest

from melora.platform.errors import KeyringUnavailableError
from melora.platform.field_encryption import (
    FieldDecryptionError,
    FieldRef,
    decrypt_field,
    encrypt_field,
)
from melora.platform.keyring import Keyring, KeyPurpose

SECRET = b"sk-super-secreto-de-lastfm-0123456789"
REF = FieldRef("lastfm_link", "session_key_ciphertext", "user-1")
PURPOSE = KeyPurpose.USER_SECRETS


def _keyring(*, version: int = 1, fill: int = 7) -> Keyring:
    return Keyring(active_version=version, keys_by_version={version: bytes([fill]) * 32})


def _encrypt(plaintext: bytes = SECRET) -> tuple[bytes, int]:
    return encrypt_field(_keyring(), PURPOSE, REF, plaintext)


def test_round_trip() -> None:
    stored, version = _encrypt()
    assert decrypt_field(_keyring(), PURPOSE, REF, stored, version) == SECRET


def test_round_trip_empty_plaintext() -> None:
    stored, version = _encrypt(b"")
    assert decrypt_field(_keyring(), PURPOSE, REF, stored, version) == b""


def test_stored_format_and_length() -> None:
    stored, version = _encrypt()
    assert stored[0] == 0x01
    assert len(stored) == 1 + 12 + len(SECRET) + 16
    assert version == 1
    assert SECRET not in stored


def test_two_encryptions_of_same_value_differ() -> None:
    first, _ = _encrypt()
    second, _ = _encrypt()
    assert first != second
    assert first[1:13] != second[1:13]


@pytest.mark.parametrize(
    "other_ref",
    [
        dataclasses.replace(REF, table="otra_tabla"),
        dataclasses.replace(REF, column="otra_columna"),
        dataclasses.replace(REF, row_id="user-2"),
    ],
    ids=["table", "column", "row_id"],
)
def test_changing_any_ref_component_fails(other_ref: FieldRef) -> None:
    stored, version = _encrypt()
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(), PURPOSE, other_ref, stored, version)


def test_changing_key_version_in_aad_fails() -> None:
    # Misma clave maestra bajo dos versiones: lo unico que cambia es la AAD.
    master = bytes([7]) * 32
    keyring = Keyring(active_version=1, keys_by_version={1: master, 2: master})
    stored, version = encrypt_field(keyring, PURPOSE, REF, SECRET)
    assert decrypt_field(keyring, PURPOSE, REF, stored, version) == SECRET
    with pytest.raises(FieldDecryptionError):
        decrypt_field(keyring, PURPOSE, REF, stored, 2)


@pytest.mark.parametrize("position", [1, 12, 13, -17, -16, -1], ids=str)
def test_tampering_any_region_fails(position: int) -> None:
    # 1 y 12: nonce; 13 y -17: ciphertext; -16 y -1: tag.
    stored, version = _encrypt()
    tampered = bytearray(stored)
    tampered[position] ^= 0x01
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(), PURPOSE, REF, bytes(tampered), version)


def test_wrong_format_byte_fails() -> None:
    stored, version = _encrypt()
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(), PURPOSE, REF, b"\x02" + stored[1:], version)


@pytest.mark.parametrize("length", [0, 1, 12, 28], ids=str)
def test_truncated_value_fails(length: int) -> None:
    stored, version = _encrypt()
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(), PURPOSE, REF, stored[:length], version)


def test_wrong_key_fails_explicitly() -> None:
    stored, version = _encrypt()
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(fill=8), PURPOSE, REF, stored, version)


def test_wrong_purpose_fails() -> None:
    stored, version = _encrypt()
    with pytest.raises(FieldDecryptionError):
        decrypt_field(_keyring(), KeyPurpose.INSTANCE_SECRETS, REF, stored, version)


def test_missing_key_version_raises_keyring_unavailable() -> None:
    stored, _ = _encrypt()
    with pytest.raises(KeyringUnavailableError):
        decrypt_field(_keyring(), PURPOSE, REF, stored, 9)


def test_old_key_version_still_decrypts_after_activating_a_new_one() -> None:
    stored, version = encrypt_field(_keyring(), PURPOSE, REF, SECRET)
    both = Keyring(active_version=2, keys_by_version={1: bytes([7]) * 32, 2: bytes([9]) * 32})
    assert decrypt_field(both, PURPOSE, REF, stored, version) == SECRET
    _, new_version = encrypt_field(both, PURPOSE, REF, SECRET)
    assert new_version == 2


def test_error_never_exposes_plaintext_or_stored_bytes() -> None:
    stored, version = _encrypt()
    tampered = stored[:-1] + bytes([stored[-1] ^ 1])
    with pytest.raises(FieldDecryptionError) as caught:
        decrypt_field(_keyring(), PURPOSE, REF, tampered, version)
    error = caught.value
    rendered = f"{error!s} {error!r} {error.args!r}"
    assert SECRET.decode() not in rendered
    assert tampered.hex() not in rendered
    assert repr(tampered) not in rendered
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    assert "lastfm_link" in rendered and "user-1" in rendered


@pytest.mark.parametrize("bad", ["", "a|b"], ids=["empty", "separator"])
def test_field_ref_rejects_ambiguous_components(bad: str) -> None:
    with pytest.raises(ValueError):
        FieldRef(bad, "c", "i")
    with pytest.raises(ValueError):
        FieldRef("t", bad, "i")
    with pytest.raises(ValueError):
        FieldRef("t", "c", bad)
