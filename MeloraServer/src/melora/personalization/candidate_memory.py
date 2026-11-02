"""Parte pura de la memoria de candidatos (M23b S9b, spec m23b §4 pasos 2 y 3).

Decide qué filas de `mix_candidate_resolution` y `lastfm_track_duration` siguen vigentes y en qué
estado queda la duración de una clave. Sin base de datos: el almacén le pasa `now` del servidor.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

#: `no_match` y `rejected` se reintentan al cabo de este tiempo; `resolved` no caduca (una pista del
#: catálogo no caduca, y la FK a `track` borra la fila en cascada si la pista desaparece).
UNRESOLVED_MEMORY_TTL = timedelta(days=30)

MemoryOutcome = Literal["resolved", "no_match", "rejected"]


@dataclass(frozen=True, slots=True)
class MemoryHit:
    """Una decisión vigente: cualquiera de los tres resultados cuenta como «decidido»."""

    outcome: MemoryOutcome
    track_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class Unqueried:
    """Sin fila vigente: nadie ha preguntado a Last.fm (o la respuesta caducó)."""


@dataclass(frozen=True, slots=True)
class NoDuration:
    """Fila vigente con `duration_s` nulo: Last.fm no la tiene. Cuenta como decidido (`no_duration`)."""


@dataclass(frozen=True, slots=True)
class Seconds:
    value: int


DurationState = Unqueried | NoDuration | Seconds


def is_current(
    *, normalizer_version: int, expires_at: datetime | None, now: datetime, current_version: int
) -> bool:
    """Vigente: versión actual del normalizador y, si caduca, `expires_at > now`."""
    if normalizer_version != current_version:
        return False
    return expires_at is None or expires_at > now


def classify_duration(
    *,
    duration_s: int | None,
    normalizer_version: int,
    expires_at: datetime,
    now: datetime,
    current_version: int,
) -> DurationState:
    """Estado de una fila de duración ya leída (`Unqueried` si no está vigente)."""
    if not is_current(
        normalizer_version=normalizer_version,
        expires_at=expires_at,
        now=now,
        current_version=current_version,
    ):
        return Unqueried()
    if duration_s is None:
        return NoDuration()
    return Seconds(duration_s)
