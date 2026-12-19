"""Relleno por etiquetas dentro de un turno.

Sólo se ejecuta con la bandera `needs_tag_fill` puesta; sin ella el turno no lee nada de esto. Añade a cada
`PlannedMix` de Daily o Discovery que lo necesita una lista aparte, `fill_candidates`, calculada con `tag_fill`.

Qué mixes lo necesitan: los que tienen **todos** sus candidatos normales decididos y, con lo que ya está resuelto
(memoria R0 o catálogo R2), menos de `TAG_FILL_UP_TO` pistas. Un mix con candidatos normales por decidir no
recibe relleno: lo normal va antes. Se recalcula entero en cada turno; lo resuelto vuelve por la memoria y lo
rechazado o sin duración se descarta antes de elegir, así que no ocupa cupo.

Tope de 12 [invariante]: `limit` de la selección sale de los huecos hasta 12 (con holgura porque algunas no
resolverán) y, además, `assemble_mix_tracks` deja de añadir relleno al llegar a 12 en total. Deep Cuts no lleva.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from melora.personalization.assembly import DAILY_MAX_TRACKS_PER_ARTIST, DISCOVERY_MAX_TRACKS_PER_ARTIST
from melora.personalization.batch_plan import BATCH_MAX_SHARED, DAILY, DISCOVERY, MixRef, PlannedMix
from melora.personalization.candidate_memory import DurationState, MemoryHit, NoDuration, preferred_providers, settle_unfetchable
from melora.personalization.generation_snapshot_store import GenerationSnapshot
from melora.personalization.graph_provider_access import ARTIST_TAGS, TAG_TRACKS, TRACK_DURATION
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.tag_fill import TAG_FILL_UP_TO, choose_fill_tags, select_tag_fill
from melora.personalization.turn_logic import assemble_mix_tracks, track_id_of

#: Se piden más candidatos que huecos porque no todos resolverán; el ensamblado corta en 12 de todos modos.
FILL_OVERASK = 3


@dataclass(frozen=True, slots=True)
class TagFillResult:
    planned: tuple[PlannedMix, ...]
    names: dict[TrackKey, tuple[str, str]]
    memory: Mapping[TrackKey, MemoryHit]
    catalog: Mapping[TrackKey, uuid.UUID]
    durations: Mapping[TrackKey, DurationState]


def _seeds_of(mix: PlannedMix, profile: Profile) -> Sequence[Seed]:
    if mix.ref[0] == DAILY:
        return [seed for seed in profile.seeds if seed.artist_key in mix.group_seed_keys]
    return profile.seeds


def _needs_fill(
    planned: Sequence[PlannedMix],
    normal_tracks: Mapping[MixRef, tuple[uuid.UUID, ...]],
    decided: set[TrackKey],
) -> list[PlannedMix]:
    return [
        mix
        for mix in planned
        if mix.ref[0] in (DAILY, DISCOVERY)
        and all(key in decided for key in mix.candidates)
        and len(normal_tracks[mix.ref]) < TAG_FILL_UP_TO
    ]


async def add_tag_fill(
    planned: tuple[PlannedMix, ...],
    *,
    profile: Profile,
    snapshot: GenerationSnapshot,
    tag_store,
    memory_store,
    memory: Mapping[TrackKey, MemoryHit],
    catalog: Mapping[TrackKey, uuid.UUID],
    durations: Mapping[TrackKey, DurationState],
    decided: set[TrackKey],
) -> TagFillResult:
    unchanged = TagFillResult(planned, {}, memory, catalog, durations)
    normal_tracks = assemble_mix_tracks(planned, memory, catalog, {})
    needy = _needs_fill(planned, normal_tracks, decided)
    if not needy:
        return unchanged

    seed_keys = sorted({seed.artist_key for mix in needy for seed in _seeds_of(mix, profile)})
    artist_tags = await tag_store.artist_tags(seed_keys, readable=snapshot.readable[ARTIST_TAGS])
    tags_by_ref = {mix.ref: choose_fill_tags(_seeds_of(mix, profile), artist_tags) for mix in needy}
    tag_keys = sorted({tag for tags in tags_by_ref.values() for tag in tags})
    if not tag_keys:
        return unchanged
    tag_tracks, fill_names = await tag_store.tag_top_tracks(tag_keys, readable=snapshot.readable[TAG_TRACKS])

    new_keys = [key for key in fill_names if key not in memory and key not in catalog and key not in durations]
    all_memory = {**memory, **await memory_store.decided(new_keys)}
    all_catalog = {**catalog, **await memory_store.exact_catalog_matches(new_keys)}
    all_durations = {
        **durations,
        **settle_unfetchable(
            await memory_store.durations(
                new_keys,
                readable=snapshot.readable[TRACK_DURATION],
                preferred=preferred_providers(snapshot.top_tracks, tag_tracks),
            ),
            fetchable=snapshot.fetchable[TRACK_DURATION],
        ),
    }

    # Rechazadas y sin duración fuera antes de elegir: si no, ocuparían cupo en cada turno sin poder entrar.
    known = set(profile.known_tracks)
    known.update(key for key, hit in all_memory.items() if hit.outcome != "resolved" or hit.track_id is None)
    known.update(key for key, state in all_durations.items() if isinstance(state, NoDuration))

    assigned: set[TrackKey] = set()
    result: list[PlannedMix] = []
    for mix in planned:
        shared = assigned | {
            track for other, tracks in snapshot.published_tracks.items() if other != mix.ref for track in tracks
        }
        fill: tuple[TrackKey, ...] = ()
        if mix.ref in tags_by_ref:
            is_discovery = mix.ref[0] == DISCOVERY
            fill = select_tag_fill(
                tags_by_ref[mix.ref],
                tag_tracks,
                known_tracks=known,
                excluded_artists=snapshot.discovery_excluded if is_discovery else frozenset(),
                # Lo ya resuelto del mix, no los 40 candidatos (los rechazados no ocupan cupo de artista).
                already_in_mix=[
                    key for key in mix.candidates if track_id_of(key, memory, catalog, {}) is not None
                ],
                shared_with_other_mixes=shared,
                max_shared=BATCH_MAX_SHARED,
                max_tracks_per_artist=(
                    DISCOVERY_MAX_TRACKS_PER_ARTIST if is_discovery else DAILY_MAX_TRACKS_PER_ARTIST
                ),
                limit=(TAG_FILL_UP_TO - len(normal_tracks[mix.ref])) * FILL_OVERASK,
            )
        assigned.update(mix.candidates)
        assigned.update(fill)
        result.append(replace(mix, fill_candidates=fill) if fill else mix)
    return TagFillResult(tuple(result), fill_names, all_memory, all_catalog, all_durations)
