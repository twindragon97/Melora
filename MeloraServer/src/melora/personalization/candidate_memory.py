"""Parte pura de la memoria de candidatos.

Decide qué filas de `mix_candidate_resolution` y `graph_track_duration` siguen vigentes y en qué
estado queda la duración de una clave. Sin base de datos: el almacén le pasa `now` del servidor.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from melora.personalization.graph_provider_access import LASTFM
from melora.personalization.profile import TrackKey

#: Proveedores que reciben la demanda de duraciones de los mixes y de los loved.
DURATION_DEMAND_PROVIDERS = (LASTFM,)

if TYPE_CHECKING:
    from melora.personalization.deep_cuts import TopTrack
    from melora.personalization.tag_fill import TagTrack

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


def combine_provider_durations(
    by_provider: Mapping[str, DurationState],
    *,
    readable: Sequence[str],
    preferred: str | None = None,
) -> DurationState:
    """Duración de una clave a partir del estado que tiene cada proveedor.

    Sólo cuentan los proveedores legibles. Gana la duración del proveedor que aportó el candidato; si no
    la tiene, la del primer legible (en el orden de `readable`) que sí. Sin segundos en ninguno, `NoDuration`
    si algún legible vigente dice que no la tiene, y `Unqueried` si nadie ha contestado.
    """
    states = [(provider, by_provider[provider]) for provider in readable if provider in by_provider]
    ordered = sorted(states, key=lambda item: item[0] != preferred)
    for _, state in ordered:
        if isinstance(state, Seconds):
            return state
    if any(isinstance(state, NoDuration) for _, state in ordered):
        return NoDuration()
    return Unqueried()


def settle_unfetchable(
    durations: Mapping[TrackKey, DurationState], *, fetchable: Sequence[str]
) -> Mapping[TrackKey, DurationState]:
    """Sin proveedor al que pedir duraciones, un `Unqueried` no cambiará nunca: se trata como `NoDuration`.

    Sólo en memoria, no se guarda nada. Con algún proveedor pedible devuelve el mapa tal cual. Sólo Last.fm
    atiende la demanda de duraciones: ListenBrainz las aprende de paso al leer etiquetas, así que que se le
    pueda pedir la capacidad no es motivo para esperar a una duración que nadie va a pedir.
    """
    if any(provider in DURATION_DEMAND_PROVIDERS for provider in fetchable):
        return durations
    return {key: NoDuration() if isinstance(state, Unqueried) else state for key, state in durations.items()}


def preferred_providers(
    top_tracks: Mapping[str, Sequence[TopTrack]],
    tag_tracks: Mapping[str, Sequence[TagTrack]],
) -> dict[TrackKey, str]:
    """`(artist_key, title_key) -> proveedor` que aportó la pista; ante dos, el primero visto."""
    preferred: dict[TrackKey, str] = {}
    for artist_key, tracks in top_tracks.items():
        for track in tracks:
            preferred.setdefault((artist_key, track.title_key), track.provider)
    for tracks in tag_tracks.values():
        for track in tracks:
            preferred.setdefault((track.artist_key, track.title_key), track.provider)
    return preferred
