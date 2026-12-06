"""Enums de dominio de las carátulas.

Atados por AT-11 a las tuplas literales de `0039_artwork` mediante `_PINNED`.
"""

from __future__ import annotations

from enum import StrEnum


class ArtworkKind(StrEnum):
    """`generated_mosaic` lo admite la migración, pero no es un valor de este enum."""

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
