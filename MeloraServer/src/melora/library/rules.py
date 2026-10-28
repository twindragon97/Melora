"""Reglas puras de playlists (M9 S2, spec §2.1 y §2.2).

Sin base de datos ni I/O. Las longitudes y topes coinciden con los CHECK de
`0024_playlist` y con los valores por defecto de los ajustes; el servicio las
pasa por parámetro cuando el ajuste difiere.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import Enum

NAME_MAX_LENGTH = 100
DESCRIPTION_MAX_LENGTH = 300
MAX_ITEMS_PER_PLAYLIST = 10_000
MAX_PLAYLISTS_PER_USER = 1_000
# Posiciones de una playlist que se miran para buscar las 4 carátulas del mosaico (M28).
MOSAIC_SCAN_LIMIT = 50

# `Cc` (controles) y `Cf` (formato: U+200B, U+202E...) no se pintan y permiten
# suplantar o esconder texto. `Cs` (sustituto suelto, `"\ud800"` en un JSON) no se
# puede codificar en UTF-8 y haría fallar el INSERT con un 500. El CHECK de `0025`
# cubre sólo `Cc`; esto es más estricto a propósito.
_REJECTED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})


class TextProblem(Enum):
    EMPTY = "empty"
    TOO_LONG = "too_long"
    CONTROL_CHARACTER = "control_character"


@dataclass(frozen=True)
class CleanedText:
    """Texto ya recortado, o el motivo del rechazo. `value` es None si la
    descripción quedó vacía (se guarda como NULL) o si hay `problem`."""

    value: str | None
    problem: TextProblem | None = None


def _has_control_character(text: str) -> bool:
    return any(unicodedata.category(char) in _REJECTED_CATEGORIES for char in text)


def clean_name(raw: str, max_length: int = NAME_MAX_LENGTH) -> CleanedText:
    """Recorta; vacío tras recortar o más largo que `max_length` se rechaza."""
    name = raw.strip()
    if not name:
        return CleanedText(None, TextProblem.EMPTY)
    if _has_control_character(name):
        return CleanedText(None, TextProblem.CONTROL_CHARACTER)
    if len(name) > max_length:
        return CleanedText(None, TextProblem.TOO_LONG)
    return CleanedText(name)


def clean_description(
    raw: str | None, max_length: int = DESCRIPTION_MAX_LENGTH
) -> CleanedText:
    """Recorta; vacía (o ausente) pasa a None, que es lo que guarda la tabla."""
    if raw is None:
        return CleanedText(None)
    description = raw.strip()
    if not description:
        return CleanedText(None)
    if _has_control_character(description):
        return CleanedText(None, TextProblem.CONTROL_CHARACTER)
    if len(description) > max_length:
        return CleanedText(None, TextProblem.TOO_LONG)
    return CleanedText(description)


def is_valid_move_target(to_index: int, item_count: int) -> bool:
    """`to_index` es la posición final, 0-based, en `[0, item_count - 1]`."""
    return 0 <= to_index < item_count


def can_add_item(item_count: int, limit: int = MAX_ITEMS_PER_PLAYLIST) -> bool:
    return item_count < limit


def can_create_playlist(live_playlist_count: int, limit: int = MAX_PLAYLISTS_PER_USER) -> bool:
    return live_playlist_count < limit
