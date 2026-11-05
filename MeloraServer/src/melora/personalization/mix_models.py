"""Vocabulario de la tabla `mix` (M23c, `docs/specifications/m23c-mixes.md` §2.1).

Los valores son los de las tuplas de la migración 0051; `tests/architecture` comprueba que
ningún miembro lo rechace el `CHECK`.
"""

from __future__ import annotations

from enum import StrEnum


class MixKind(StrEnum):
    DAILY = "daily"
    DISCOVERY = "discovery"
    DEEP_CUTS = "deep_cuts"
    ARTIST = "artist"
    GENRE = "genre"
    RADIO = "radio"


class MixSeedKind(StrEnum):
    ARTIST = "artist"
    TAG = "tag"


class MixOrigin(StrEnum):
    """`system`: la genera el sistema; `on_demand`: la pidió el usuario con «Go to radio»."""

    SYSTEM = "system"
    ON_DEMAND = "on_demand"


class RadioEntryKind(StrEnum):
    """Desde dónde se pidió una radio bajo demanda."""

    TRACK = "track"
    ALBUM = "album"
    ARTIST = "artist"
