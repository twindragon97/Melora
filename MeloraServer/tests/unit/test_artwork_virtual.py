"""`virtual_artwork_id` (M27 S-live0, spec m27-backfill-live.md 2.3 C1)."""

from __future__ import annotations

import uuid

import pytest

from melora.media.artwork_virtual import (
    VirtualArtworkKind,
    is_virtual_artwork_id,
    virtual_artwork_id,
)
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_OTHER_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(1, 33))})
_ENTITY_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def test_fixed_vector_freezes_label_and_derivation() -> None:
    assert virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, _ENTITY_ID) == uuid.UUID(
        "1051dde9-ae7e-89f0-8c17-8394db69acbc"
    )
    assert virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, _ENTITY_ID) == uuid.UUID(
        "be5db471-2947-8d79-bb59-6ad747ad62d3"
    )


@pytest.mark.parametrize("kind", list(VirtualArtworkKind))
def test_version_and_variant_bits(kind: VirtualArtworkKind) -> None:
    for _ in range(50):
        virtual = virtual_artwork_id(_KEYRING, kind, uuid.uuid4())
        assert virtual.version == 8
        assert virtual.variant == uuid.RFC_4122
        assert virtual.bytes[8] >> 6 == 0b10


def test_is_deterministic() -> None:
    first = virtual_artwork_id(_KEYRING, VirtualArtworkKind.ARTIST, _ENTITY_ID)
    assert virtual_artwork_id(_KEYRING, VirtualArtworkKind.ARTIST, _ENTITY_ID) == first


def test_different_kinds_give_different_ids() -> None:
    ids = {virtual_artwork_id(_KEYRING, kind, _ENTITY_ID) for kind in VirtualArtworkKind}
    assert len(ids) == len(VirtualArtworkKind)


def test_different_keys_give_different_ids() -> None:
    assert virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, _ENTITY_ID) != virtual_artwork_id(
        _OTHER_KEYRING, VirtualArtworkKind.TRACK, _ENTITY_ID
    )


def test_is_virtual_artwork_id_distinguishes_virtual_from_uuid4() -> None:
    assert is_virtual_artwork_id(virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, _ENTITY_ID))
    assert not is_virtual_artwork_id(uuid.uuid4())


def test_entity_id_must_be_a_uuid_not_a_string() -> None:
    with pytest.raises(TypeError):
        virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, "browse-id-123")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, str(_ENTITY_ID))  # type: ignore[arg-type]


def test_retired_saved_external_album_kind_is_rejected() -> None:
    # Retirado con la tabla (L-S2): no se acuña ningun `V` nuevo de ese tipo.
    with pytest.raises(ValueError):
        virtual_artwork_id(_KEYRING, "saved_external_album", _ENTITY_ID)  # type: ignore[arg-type]


def test_unknown_kind_is_rejected() -> None:
    with pytest.raises(ValueError):
        virtual_artwork_id(_KEYRING, "playlist", _ENTITY_ID)  # type: ignore[arg-type]
