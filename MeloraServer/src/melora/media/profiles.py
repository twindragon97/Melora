"""Perfiles de reproducción que se pueden pedir.

Conjunto cerrado: `prf` va dentro de la firma del ticket y la ruta de bytes lo
compara tal cual, así que un perfil que el servidor no publica no puede
llegar a firmarse. `compat_aac` se deja fuera a propósito: está desactivado
por defecto y solo se activa si alguna plataforma lo necesita.

Solo `original` y `high`, que se sirven como T0/T1 (el fichero tal cual, o
remuxeado). `medium`, `low` y `data_saver` no se publican: un perfil de bitrate
inferior al del asset es T2 (transcodificación), que el servidor no hace. Un
ticket de `low` prometería algo que el servidor no puede servir, y el ticket
promete lo contrario (un ticket de `low` no sirve `original` ni al revés).
"""

from __future__ import annotations

DEFAULT_PLAYBACK_PROFILE = "original"

PLAYBACK_PROFILES: frozenset[str] = frozenset({DEFAULT_PLAYBACK_PROFILE, "high"})

#: Entra en el `ETag`. Subirlo si cambia lo que significa
#: servir un perfil (hoy, nada se transforma y el valor no ha tenido que moverse).
PROFILE_VERSION = 1
