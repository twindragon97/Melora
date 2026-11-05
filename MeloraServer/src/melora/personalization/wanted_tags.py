"""Qué etiquetas pedir a Last.fm para el relleno (M23b S3b-1, spec m23b-generation §3.6 y §7.1).

Puro: sin base, sin red y sin reloj.

`needs_tag_fill` es una bandera por usuario en `mix_generation_state` [DM-58], así que no dice qué mix
necesita relleno. Quien llama pasa en `needs_fill` los `MixRef` que sí lo necesitan (Daily y Discovery
planificados por debajo de `TAG_FILL_UP_TO`); esta función no adivina. Deep Cuts no tiene relleno y se
ignora aunque venga en `needs_fill`.

Genre (m23c §4.3, ADR-0038 §2) es la excepción: sus etiquetas son material normal y se piden siempre, por las
`tag_keys` del propio mix planificado, sin pasar por `needs_fill`.

Semillas: las del grupo en Daily (`group_seed_keys`) y todas en Discovery. Las etiquetas de cada mix son
las de `choose_fill_tags`. De ellas sólo se piden las que faltan en la caché (sin fila o con otra
`normalizer_version`) o han vencido (`next_due_at <= now`).

Salida: pares `(tag_key, tag_name)`, sin repetidos, en el orden de los mixes planificados y, dentro de
cada mix, el de sus etiquetas.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from melora.personalization.batch_plan import DAILY, DISCOVERY, MixRef, PlannedMix
from melora.personalization.genre_mix import GenreCandidate
from melora.personalization.mix_models import MixKind
from melora.personalization.profile import Profile, Seed
from melora.personalization.tag_fill import ArtistTag, choose_fill_tags


@dataclass(frozen=True, slots=True)
class TagCacheState:
    normalizer_version: int
    next_due_at: datetime


def _seeds_for(profile: Profile, mix: PlannedMix) -> Sequence[Seed]:
    if mix.ref[0] == DAILY:
        group = set(mix.group_seed_keys)
        return [seed for seed in profile.seeds if seed.artist_key in group]
    return profile.seeds


def _tag_name(tag_key: str, artist_tags: Mapping[str, Sequence[ArtistTag]]) -> str:
    """Nombre de la entrada con mayor `count`; en empate, la del primer artista por clave."""
    best: ArtistTag | None = None
    for artist_key in sorted(artist_tags):
        for tag in artist_tags[artist_key]:
            if tag.tag_key == tag_key and tag.tag_name and (best is None or tag.count > best.count):
                best = tag
    return best.tag_name if best else tag_key


def _is_missing_or_due(
    tag_key: str, tag_cache: Mapping[str, TagCacheState], now: datetime, current_version: int
) -> bool:
    state = tag_cache.get(tag_key)
    return state is None or state.normalizer_version != current_version or state.next_due_at <= now


def wanted_tags(
    profile: Profile,
    planned: Sequence[PlannedMix],
    needs_fill: Collection[MixRef],
    artist_tags: Mapping[str, Sequence[ArtistTag]],
    tag_cache: Mapping[str, TagCacheState],
    *,
    now: datetime,
    current_version: int,
    genre_candidates: Sequence[GenreCandidate] = (),
) -> tuple[tuple[str, str], ...]:
    wanted: dict[str, str] = {}
    for mix in planned:
        if mix.ref[0] == MixKind.GENRE.value:
            # Genre usa la etiqueta como material normal (m23c §4.3): se pide siempre, con o sin `needs_fill`.
            tag_keys: Sequence[str] = mix.tag_keys
        elif mix.ref in needs_fill and mix.ref[0] in (DAILY, DISCOVERY):
            tag_keys = choose_fill_tags(_seeds_for(profile, mix), artist_tags)
        else:
            continue
        for tag_key in tag_keys:
            if tag_key not in wanted and _is_missing_or_due(tag_key, tag_cache, now, current_version):
                wanted[tag_key] = _tag_name(tag_key, artist_tags)
    # Un Genre sólo se planifica si ya tiene material, y el material sólo llega si se pidió su etiqueta: las
    # etiquetas de los candidatos se piden aunque el mix aún no esté planificado, para no cerrar ese círculo.
    for candidate in genre_candidates:
        for tag_key in candidate.tag_keys:
            if tag_key not in wanted and _is_missing_or_due(tag_key, tag_cache, now, current_version):
                wanted[tag_key] = _tag_name(tag_key, artist_tags)
    return tuple(wanted.items())
