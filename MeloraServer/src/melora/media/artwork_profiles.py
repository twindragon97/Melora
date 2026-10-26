"""Escalera de perfiles de carátula (M27 spec §2.4, D-247.2).

Los nombres son opacos para el cliente: nunca codifica las cifras (ADR-0007 §9). Las
cifras son el lado mayor máximo del derivado; un original menor no se amplía.
"""

from __future__ import annotations

from typing import Final

ARTWORK_PROFILES: Final[tuple[tuple[str, int], ...]] = (
    ("p1", 192),
    ("p2", 320),
    ("p3", 480),
    ("p4", 720),
    ("p5", 1200),
)

ARTWORK_PROFILE_NAMES: Final[frozenset[str]] = frozenset(name for name, _ in ARTWORK_PROFILES)
