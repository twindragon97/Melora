"""Planificador puro de la tanda de mixes de un usuario (M23b S7e, spec m23b-generation §3.2 a §3.5).

Sin base, sin red y sin reloj. Recibe el perfil y las cachés ya cargadas y devuelve, para cada mix, la
lista ordenada de candidatos **antes** de resolver. No rellena (el relleno por tags lo pide el bucle de
turnos cuando faltan huecos) ni publica: un mix sin candidatos sale con la tupla vacía.

Reglas de la tanda:
- Orden de asignación: Daily por `slot`, después Discovery y después Deep Cuts. Sin semillas no hay
  Daily y Discovery y Deep Cuts salen vacíos.
- Solape (m23c §4.6): dentro de una familia (Daily+Discovery+Deep Cuts · Artist · Genre · Radio sugerida)
  como mucho 1 pista común; entre familias, `CROSS_FAMILY_MAX_SHARED`; la radio `on_demand` no tiene regla.
  Lo que sigue describe la regla dentro de una familia. Se cumple con un
  único conjunto (los ya asignados en la tanda + los publicados de los demás mixes) y `max_shared=1`:
  cada mix comparte como mucho 1 pista con la unión, y por tanto como mucho 1 con cada uno. Es más
  estricto que la regla por pares (no deja 1 con el Daily 1 y otra con el Daily 2), pero es lo más
  simple que la cumple. Los publicados cuentan porque un mix que no se republique sigue visible junto
  a los nuevos. Las pistas publicadas del propio mix no cuentan: esa lista se sustituye, y su
  rotación la cubren las recientes.
- Las recientes de las 2 generaciones anteriores van por mix: cada selector sólo ve las suyas.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from melora.personalization.artist_mix import ARTIST_MIX_MAX, select_artist_mix, select_artist_seeds
from melora.personalization.daily import select_daily
from melora.personalization.daily_groups import SimilarGraph, group_seeds
from melora.personalization.deep_cuts import TopTrack, select_deep_cuts
from melora.personalization.discovery import select_discovery
from melora.personalization.genre_mix import (
    GENRE_MAX_TRACK_OVERLAP,
    GENRE_MIX_MAX,
    GENRE_MIX_MAX_LIMIT,
    GenreCandidate,
    select_genre_mix,
    select_genre_tags,
    track_overlap,
)
from melora.personalization.mix_models import MixKind, MixOrigin, MixPresentation, MixSeedKind
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.radio_mix import (
    RADIO_SUGGESTED_MAX,
    RADIO_SUGGESTED_MAX_LIMIT,
    select_radio_mix,
    select_radio_seed,
)
from melora.personalization.radio_on_demand import OnDemandRadio, select_on_demand_radio
from melora.personalization.tag_fill import ArtistTag, TagTrack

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

#: Pistas comunes permitidas entre dos mixes de familias distintas (m23c §4.6, `cross_family_max_shared`).
CROSS_FAMILY_MAX_SHARED = 5

#: Identidad de un mix. Los tres antiguos: `(kind, slot)`. Los de semilla: `(kind, 0, origin, seed_key)`
#: (m23c §2.1, `uq_mix_user_kind_seed`). La forma de dos elementos se conserva para no tocar a quien ya
#: indexa `ref[0]` y `ref[1]`; `slot` vale 0 en los sembrados.
MixRef = tuple[str, int] | tuple[str, int, str, str]

_FAMILY_OF_KIND = {
    MixKind.DAILY.value: "classic",
    MixKind.DISCOVERY.value: "classic",
    MixKind.DEEP_CUTS.value: "classic",
    MixKind.ARTIST.value: "artist",
    MixKind.GENRE.value: "genre",
    MixKind.RADIO.value: "radio",
}


def seeded_ref(kind: str, origin: str, seed_key: str) -> MixRef:
    return (kind, SINGLE_SLOT, origin, seed_key)


def seed_of(ref: MixRef) -> tuple[str, str] | None:
    """`(origin, seed_key)` de un mix con semilla; `None` en los tres antiguos."""
    return (ref[2], ref[3]) if len(ref) == 4 else None


def family_of(ref: MixRef) -> str | None:
    """La familia de solape de un mix (m23c §4.6); `None` en la radio `on_demand`, que no tiene regla."""
    if len(ref) == 4 and ref[2] == MixOrigin.ON_DEMAND.value:
        return None
    return _FAMILY_OF_KIND[ref[0]]


def overlap_sets(
    ref: MixRef,
    assigned: Mapping[MixRef, Collection[TrackKey]],
    published: Mapping[MixRef, Collection[TrackKey]],
) -> tuple[frozenset[TrackKey], frozenset[TrackKey]]:
    """Las pistas de los demás mixes, separadas en `(misma familia, otras familias)`.

    Cuentan las ya asignadas en la tanda y las publicadas, salvo las del propio mix (esa lista se sustituye).
    La radio `on_demand` ni cuenta ni recibe regla.
    """
    family = family_of(ref)
    if family is None:
        return frozenset(), frozenset()
    same: set[TrackKey] = set()
    other: set[TrackKey] = set()
    for source in (assigned, published):
        for other_ref, tracks in source.items():
            other_family = family_of(other_ref)
            if other_ref == ref or other_family is None:
                continue
            (same if other_family == family else other).update(tracks)
    return frozenset(same), frozenset(other)


def limit_cross_family_overlap(
    candidates: Sequence[TrackKey], other_family_tracks: Collection[TrackKey], max_shared: int
) -> tuple[TrackKey, ...]:
    """Los candidatos, en orden, con como mucho `max_shared` de los que ya están en otra familia."""
    kept: list[TrackKey] = []
    shared_used = 0
    for track in candidates:
        if track in other_family_tracks:
            if shared_used >= max_shared:
                continue
            shared_used += 1
        kept.append(track)
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class PlannedMix:
    ref: MixRef
    candidates: tuple[TrackKey, ...]
    #: Sólo en Daily: las semillas del grupo, para que el relleno sepa de cuáles tirar.
    group_seed_keys: tuple[str, ...] = ()
    #: Relleno por etiquetas (DM-57), aparte de `candidates`: sólo lo añade el turno cuando la bandera
    #: `needs_tag_fill` está puesta. Entra al final del mix y sólo hasta `TAG_FILL_UP_TO` pistas en total.
    fill_candidates: tuple[TrackKey, ...] = ()
    #: Título, orden y semilla que escribe el publicador. Obligatoria en los mixes con semilla; `None` en los antiguos.
    presentation: MixPresentation | None = None
    #: Sólo en Genre: las etiquetas de Last.fm del género, de las que `wanted_tags` pide `tag.getTopTracks`.
    tag_keys: tuple[str, ...] = ()


def genre_presentation(candidate: GenreCandidate, display_order: int) -> MixPresentation:
    """«<Género> Mix»; la semilla es la clave canónica del género (va en el ref) y su nombre, el visible."""
    return MixPresentation(
        title=f"{candidate.name} Mix", display_order=display_order, seed_kind=MixSeedKind.TAG.value,
        seed_name=candidate.name,
    )


def artist_presentation(seed: Seed, display_order: int) -> MixPresentation:
    """«<Artista> Mix» (D-322.2); `display_order` es la posición en la selección por peso."""
    return MixPresentation(
        title=f"{seed.name} Mix", display_order=display_order, seed_kind=MixSeedKind.ARTIST.value,
        seed_name=seed.name,
    )


def radio_presentation(seed: Seed, display_order: int) -> MixPresentation:
    """«<Artista> Radio» (§4.4); el origen `system` lo da el ref."""
    return MixPresentation(
        title=f"{seed.name} Radio", display_order=display_order, seed_kind=MixSeedKind.ARTIST.value,
        seed_name=seed.name,
    )


def _select_radio_seeds(
    profile: Profile,
    similar: SimilarGraph,
    recent_plays: Mapping[str, int],
    radio_suggested_max: int,
    *,
    excluded_keys: Collection[str],
    held_key: str | None,
    previous_key: str | None,
) -> dict[MixRef, tuple[Seed, int]]:
    limit = min(max(radio_suggested_max, 0), RADIO_SUGGESTED_MAX_LIMIT)
    taken = set(excluded_keys)
    chosen: dict[MixRef, tuple[Seed, int]] = {}
    for order in range(limit):
        seed = select_radio_seed(
            profile.seeds, similar, recent_plays,
            excluded_keys=taken, held_key=held_key, previous_key=previous_key,
        )
        if seed is None:
            break
        taken.add(seed.artist_key)
        chosen[seeded_ref(MixKind.RADIO.value, MixOrigin.SYSTEM.value, seed.artist_key)] = (seed, order)
    return chosen


def seeded_candidates(
    profile: Profile,
    similar: SimilarGraph,
    artist_tags: Mapping[str, Sequence[ArtistTag]],
    radio_recent_plays: Mapping[str, int],
    *,
    held_radio_seed: str | None,
    previous_radio_seed: str | None,
) -> frozenset[tuple[str, str]]:
    """`(kind, seed_key)` de los mixes `system` con semilla que la selección todavía considera (D-325.2).

    Es más ancho que el plan del turno a propósito: un Genre que pierde el solape o no tiene material este turno
    sigue siendo candidato, y un mix sembrado vencido sólo se borra cuando su semilla ya no lo es.
    """
    artist_seeds = select_artist_seeds(profile, similar)
    candidates = {(MixKind.ARTIST.value, seed.artist_key) for seed in artist_seeds}
    candidates |= {
        (MixKind.GENRE.value, candidate.genre_key)
        for candidate in select_genre_tags(profile, artist_tags)[:GENRE_MIX_MAX]
    }
    radio_seeds = _select_radio_seeds(
        profile, similar, radio_recent_plays, RADIO_SUGGESTED_MAX,
        excluded_keys={seed.artist_key for seed in artist_seeds},
        held_key=held_radio_seed, previous_key=previous_radio_seed,
    )
    candidates |= {(MixKind.RADIO.value, seed.artist_key) for seed, _ in radio_seeds.values()}
    return frozenset(candidates)


def unverifiable_seeded(
    existing_refs: Collection[MixRef],
    profile: Profile,
    seed_graph_known: Collection[str],
    artist_tags: Mapping[str, Sequence[ArtistTag]],
) -> frozenset[tuple[str, str]]:
    """`(kind, seed_key)` de los mixes `system` existentes cuya salida no se puede afirmar con los datos de hoy.

    Un mix no desaparece por una falta temporal de datos (caché vencida, Last.fm caído). Artist y radio: su semilla
    sigue en el perfil y su grafo de similares aún no se leyó, así que no se sabe si dejó de bastar. Genre: ninguna
    semilla tiene etiquetas cargadas, así que no se sabe qué géneros siguen ahí.
    """
    profile_keys = {seed.artist_key for seed in profile.seeds}
    tags_loaded = any(artist_tags.values())
    protected: set[tuple[str, str]] = set()
    for ref in existing_refs:
        seed = seed_of(ref)
        if seed is None or seed[0] != MixOrigin.SYSTEM.value:
            continue
        kind, seed_key = ref[0], seed[1]
        if kind == MixKind.GENRE.value:
            if not tags_loaded:
                protected.add((kind, seed_key))
        elif seed_key in profile_keys and seed_key not in seed_graph_known:
            protected.add((kind, seed_key))
    return frozenset(protected)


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
    cross_family_max_shared: int = CROSS_FAMILY_MAX_SHARED,
    artist_mix_max: int = ARTIST_MIX_MAX,
    artist_tags: Mapping[str, Sequence[ArtistTag]] | None = None,
    tag_tracks: Mapping[str, Sequence[TagTrack]] | None = None,
    genre_mix_max: int = GENRE_MIX_MAX,
    radio_recent_plays: Mapping[str, int] | None = None,
    held_radio_seed: str | None = None,
    previous_radio_seed: str | None = None,
    radio_suggested_max: int = RADIO_SUGGESTED_MAX,
    on_demand_radios: Sequence[OnDemandRadio] = (),
) -> tuple[PlannedMix, ...]:
    groups = group_seeds(profile.seeds, similar)
    # La radio `on_demand` va la primera de la tanda (m23c §4.5): la pidió el usuario.
    on_demand_by_ref: dict[MixRef, OnDemandRadio] = {radio.ref: radio for radio in on_demand_radios}
    refs: list[MixRef] = list(on_demand_by_ref)
    refs += [(DAILY, group.slot) for group in groups]
    if groups:
        refs += [(DISCOVERY, SINGLE_SLOT), (DEEP_CUTS, SINGLE_SLOT)]
    # Artist va detrás de los antiguos y por `display_order` (m23c §4.6); no depende de que haya grupos de Daily.
    artist_seeds = {
        seeded_ref(MixKind.ARTIST.value, MixOrigin.SYSTEM.value, seed.artist_key): (seed, order)
        for order, seed in enumerate(select_artist_seeds(profile, similar, artist_mix_max=artist_mix_max))
    }
    refs += list(artist_seeds)
    # Genre va detrás de Artist y no consume semillas de artista (§4.1). Entran en el plan todas las etiquetas que
    # pasan el filtro por semillas, en orden de puntuación; el tope y el solape de pistas se aplican al montar.
    genre_candidates = {
        seeded_ref(MixKind.GENRE.value, MixOrigin.SYSTEM.value, candidate.genre_key): candidate
        for candidate in select_genre_tags(profile, artist_tags or {})
    }
    tag_tracks = tag_tracks or {}
    genre_limit = min(max(genre_mix_max, 0), GENRE_MIX_MAX_LIMIT)
    genre_raw: list[tuple[TrackKey, ...]] = []
    refs += list(genre_candidates)
    # Radio sugerida va detrás de Genre; su semilla no puede ser la de un Artist mix (§4.1 paso 2).
    radio_seeds = _select_radio_seeds(
        profile, similar, radio_recent_plays or {}, radio_suggested_max,
        excluded_keys={seed.artist_key for seed, _ in artist_seeds.values()},
        held_key=held_radio_seed, previous_key=previous_radio_seed,
    )
    refs += list(radio_seeds)
    groups_by_slot = {group.slot: group for group in groups}
    daily_top_tracks = {
        artist: [(track.title_key, track.rank) for track in tracks]
        for artist, tracks in top_tracks.items()
    }

    assigned: dict[MixRef, tuple[TrackKey, ...]] = {}
    planned: list[PlannedMix] = []
    for ref in refs:
        shared, other_family = overlap_sets(ref, assigned, published_tracks)
        recent = recent_tracks.get(ref, frozenset())
        kind, slot = ref[0], ref[1]
        group_seed_keys: tuple[str, ...] = ()
        presentation: MixPresentation | None = None
        tag_keys: tuple[str, ...] = ()
        if ref in on_demand_by_ref:
            radio = on_demand_by_ref[ref]
            presentation = radio_presentation(radio.seed, 0)
            candidates = select_on_demand_radio(profile, radio, similar, daily_top_tracks, excluded=excluded)
        elif kind == DAILY:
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
        elif kind == DEEP_CUTS:
            candidates = select_deep_cuts(
                profile, top_tracks,
                recent_tracks=recent, shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED,
                target=candidate_target, excluded=excluded,
            )
        elif kind == MixKind.ARTIST.value:
            seed, order = artist_seeds[ref]
            presentation = artist_presentation(seed, order)
            candidates = select_artist_mix(
                profile, seed, similar, daily_top_tracks,
                recent_tracks=recent, shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED,
                target=candidate_target, excluded=excluded,
            )
        elif kind == MixKind.GENRE.value:
            if len(genre_raw) >= genre_limit:
                continue
            genre = genre_candidates[ref]
            raw = select_genre_mix(
                profile, genre, tag_tracks, recent_tracks=recent, target=candidate_target, excluded=excluded
            )
            # Solape de pistas (§4.3): el de menos puntuación cede su sitio a la siguiente etiqueta. Se compara el
            # material entero, antes del tope de 1 pista común de la familia, que si no lo dejaría siempre en cero.
            if not raw or any(track_overlap(raw, earlier) >= GENRE_MAX_TRACK_OVERLAP for earlier in genre_raw):
                continue
            genre_raw.append(raw)
            presentation = genre_presentation(genre, len(genre_raw) - 1)
            tag_keys = genre.tag_keys
            candidates = limit_cross_family_overlap(raw, shared, BATCH_MAX_SHARED)
        elif kind == MixKind.RADIO.value:
            seed, order = radio_seeds[ref]
            presentation = radio_presentation(seed, order)
            candidates = select_radio_mix(
                profile, seed, similar, daily_top_tracks,
                recent_tracks=recent, shared_with_other_mixes=shared, max_shared=BATCH_MAX_SHARED,
                target=candidate_target, excluded=excluded,
            )
        else:
            raise ValueError(f"plan_batch no sabe planificar un mix de tipo {kind!r}")
        candidates = limit_cross_family_overlap(candidates, other_family, cross_family_max_shared)
        assigned[ref] = candidates
        planned.append(PlannedMix(ref, candidates, group_seed_keys, presentation=presentation, tag_keys=tag_keys))
    return tuple(planned)
