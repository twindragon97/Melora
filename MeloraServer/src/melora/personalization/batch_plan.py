"""Planificador puro de la tanda de mixes de un usuario (M23b S7e, spec m23b-generation §3.2 a §3.5).

Sin base, sin red y sin reloj. Recibe el perfil y las cachés ya cargadas y devuelve, para cada mix, la
lista ordenada de candidatos **antes** de resolver. No rellena (el relleno por tags lo pide el bucle de
turnos cuando faltan huecos) ni publica: un mix sin candidatos sale con la tupla vacía.

Reglas de la tanda:
- Orden de asignación: Daily por `slot`, después Discovery y después Deep Cuts. Sin semillas no hay
  Daily y Discovery y Deep Cuts salen vacíos.
- Entre dos mixes del usuario, como mucho 1 pista común, también con los publicados. Se cumple con un
  único conjunto (los ya asignados en la tanda + los publicados de los demás mixes) y `max_shared=1`:
  cada mix comparte como mucho 1 pista con la unión, y por tanto como mucho 1 con cada uno. Es más
  estricto que la regla por pares (no deja 1 con el Daily 1 y otra con el Daily 2), pero es lo más
  simple que la cumple. Los publicados cuentan porque un mix que no se republique sigue visible junto
  a los nuevos. Las pistas publicadas del propio mix no cuentan: esa lista se sustituye, y su
  rotación la cubren las recientes.
- Las recientes de las 2 generaciones anteriores van por mix: cada selector sólo ve las suyas.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from melora.personalization.daily import select_daily
from melora.personalization.daily_groups import SimilarGraph, group_seeds
from melora.personalization.deep_cuts import TopTrack, select_deep_cuts
from melora.personalization.discovery import select_discovery
from melora.personalization.profile import Profile, TrackKey

DAILY = "daily"
DISCOVERY = "discovery"
DEEP_CUTS = "deep_cuts"
#: `mix.slot` de los mixes que no son Daily: la 0047 exige 0 (spec §6); Daily va de 1 a 6.
SINGLE_SLOT = 0

#: Como mucho una pista común entre dos mixes del usuario.
BATCH_MAX_SHARED = 1
#: Candidatos por mix: más que los 25 huecos, porque no todos resolverán (H medido 64-87 %, mediciones-m23b)
#: y un turno resuelve sólo 10 (DM-42). Propio, revisable con el `H` real de `show`.
DEFAULT_CANDIDATE_TARGET = 40

MixRef = tuple[str, int]


@dataclass(frozen=True, slots=True)
class PlannedMix:
    ref: MixRef
    candidates: tuple[TrackKey, ...]
    #: Sólo en Daily: las semillas del grupo, para que el relleno sepa de cuáles tirar.
    group_seed_keys: tuple[str, ...] = ()
    #: Relleno por etiquetas (DM-57), aparte de `candidates`: sólo lo añade el turno cuando la bandera
    #: `needs_tag_fill` está puesta. Entra al final del mix y sólo hasta `TAG_FILL_UP_TO` pistas en total.
    fill_candidates: tuple[TrackKey, ...] = ()


def plan_batch(
    profile: Profile,
    similar: SimilarGraph,
    top_tracks: Mapping[str, tuple[TopTrack, ...] | list[TopTrack]],
    discovery_excluded: Collection[str],
    *,
    recent_tracks: Mapping[MixRef, Collection[TrackKey]],
    recent_artists: Collection[str],
    published_tracks: Mapping[MixRef, Collection[TrackKey]],
    candidate_target: int = DEFAULT_CANDIDATE_TARGET,
    excluded: Collection[TrackKey] = frozenset(),
) -> tuple[PlannedMix, ...]:
    groups = group_seeds(profile.seeds, similar)
    refs: list[MixRef] = [(DAILY, group.slot) for group in groups]
    if groups:
        refs += [(DISCOVERY, SINGLE_SLOT), (DEEP_CUTS, SINGLE_SLOT)]
    groups_by_slot = {group.slot: group for group in groups}
    daily_top_tracks = {
        artist: [(track.title_key, track.rank) for track in tracks]
        for artist, tracks in top_tracks.items()
    }

    assigned: set[TrackKey] = set()
    planned: list[PlannedMix] = []
    for ref in refs:
        shared = assigned | {
            track for other, tracks in published_tracks.items() if other != ref for track in tracks
        }
        recent = recent_tracks.get(ref, frozenset())
        kind, slot = ref
        group_seed_keys: tuple[str, ...] = ()
        if kind == DAILY:
            group = groups_by_slot[slot]
            group_seed_keys = group.seed_keys
            candidates = select_daily(
                profile, group, similar, daily_top_tracks,
                recent_tracks=recent, shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED,
                target=candidate_target, excluded=excluded,
            )
        elif kind == DISCOVERY:
            candidates = select_discovery(
                profile, similar, daily_top_tracks, discovery_excluded,
                recent_tracks=recent, recent_artists=recent_artists,
                shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED, target=candidate_target,
                excluded_tracks=excluded,
            )
        else:
            candidates = select_deep_cuts(
                profile, top_tracks,
                recent_tracks=recent, shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED,
                target=candidate_target, excluded=excluded,
            )
        assigned.update(candidates)
        planned.append(PlannedMix(ref, candidates, group_seed_keys))
    return tuple(planned)
