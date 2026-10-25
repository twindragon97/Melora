"""Enums de dominio de las carátulas (M27, ADR-0007 §1).

Atados por AT-11 a las tuplas literales de `0039_artwork` mediante `_PINNED`.
"""

from __future__ import annotations

from enum import StrEnum


class ArtworkKind(StrEnum):
    """`generated_mosaic` llega con los mosaicos (spec M27 §1.2)."""

    COVER = "cover"
    ARTIST = "artist"


class ArtworkPersistence(StrEnum):
    TEMPORARY_TTL = "temporary_ttl"
    PERSISTENT = "persistent"


class ArtworkState(StrEnum):
    PENDING = "pending"
    AVAILABLE = "available"
    FAILED = "failed"
    MISSING = "missing"
    PERMANENTLY_UNAVAILABLE = "permanently_unavailable"
