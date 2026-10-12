"""Perfiles de reproducción que se pueden pedir (ADR-0008 §4.3).

Conjunto cerrado: `prf` va dentro de la firma del ticket y la ruta de bytes lo
compara tal cual, así que un perfil que el servidor no publica no puede
llegar a firmarse. `compat_aac` se deja fuera a propósito: está desactivado
por defecto y solo se activa si alguna plataforma incumple ADR-0008 §3.

Solo `original` y `high`, que se sirven como T0/T1 (el fichero tal cual, o
remuxeado). `medium`, `low` y `data_saver` **vuelven con D-72**: por la regla 3
de ADR-0008 §5.1 un perfil de bitrate inferior al del asset es T2
(transcodificación), y D-120 saca T2 de M17. Un ticket de `low` prometería
algo que el servidor no puede servir, y el ticket promete lo contrario
(ADR-0006 §9.5: un ticket de `low` no sirve `original` ni al revés).
"""

from __future__ import annotations

DEFAULT_PLAYBACK_PROFILE = "original"

PLAYBACK_PROFILES: frozenset[str] = frozenset({DEFAULT_PLAYBACK_PROFILE, "high"})

#: ADR-0008 §3 / §5.2: entra en el `ETag`. Subirlo si cambia lo que significa
#: servir un perfil (hoy, nada se transforma y el valor no ha tenido que moverse).
PROFILE_VERSION = 1
