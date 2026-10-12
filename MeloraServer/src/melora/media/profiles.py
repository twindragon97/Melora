"""Perfiles de reproducción que se pueden pedir (ADR-0008 §4.3).

Conjunto cerrado: `prf` va dentro de la firma del ticket y la ruta de bytes lo
compara tal cual, así que un perfil que el servidor no publica no puede
llegar a firmarse. `compat_aac` se deja fuera a propósito: está desactivado
por defecto y solo se activa si alguna plataforma incumple ADR-0008 §3.
"""

from __future__ import annotations

DEFAULT_PLAYBACK_PROFILE = "original"

PLAYBACK_PROFILES: frozenset[str] = frozenset(
    {DEFAULT_PLAYBACK_PROFILE, "high", "medium", "low", "data_saver"}
)
