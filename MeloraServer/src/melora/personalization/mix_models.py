"""Vocabulario de la tabla `mix` (M23c, `docs/specifications/m23c-mixes.md` §2.1).

Los valores son los de las tuplas de la migración 0051; `tests/architecture` comprueba que
ningún miembro lo rechace el `CHECK`.
"""

from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class MixPresentation:
    """Lo que el servidor escribe para pintar el mix. Obligatorio en los de semilla; en los antiguos, opcional."""

    title: str | None = None
    #: Orden de pintado dentro de la familia (por peso de la semilla). No es único.
    display_order: int = 0
    seed_kind: str | None = None
    seed_name: str | None = None


class RadioEntryKind(StrEnum):
    """Desde dónde se pidió una radio bajo demanda."""

    TRACK = "track"
    ALBUM = "album"
    ARTIST = "artist"
