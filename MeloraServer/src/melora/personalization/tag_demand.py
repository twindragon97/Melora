"""Qué etiquetas hay que pedir a Last.fm para un usuario.

Las pide el bucle de señales, nunca el generador. Sin demanda o sin la bandera `needs_tag_fill`, no se lee nada
más que el estado. `needs_fill` son los mixes Daily y Discovery planificados con menos de `TAG_FILL_UP_TO` pistas
en su `MixProgress` (resueltas o asignadas): la bandera ya dice que algún mix lo necesita y esto dice cuáles. Es
una aproximación del criterio exacto del turno (ensamblado `< 12` y totalmente decidido), que exigiría la memoria
y el catálogo; pedir una etiqueta de más cuesta una llamada compartida y cacheada 7 d, y una de menos la corrige
el turno siguiente.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.personalization.batch_plan import DAILY, DISCOVERY
from melora.personalization.generation_state_store import DEMAND_NONE
from melora.personalization.generation_turn import load_snapshot, settle_plan
from melora.personalization.genre_mix import GENRE_MIX_MAX, select_genre_tags
from melora.personalization.graph_provider_access import LASTFM
from melora.personalization.tag_fill import TAG_FILL_UP_TO
from melora.personalization.turn_queue import MixProgress
from melora.personalization.wanted_tags import wanted_tags

_NEVER_PUBLISHED = MixProgress(published=False, filled=0)


async def wanted_tags_for(
    user_id: uuid.UUID,
    *,
    state_store,
    profile_store,
    snapshot_store,
    memory_store,
    tag_store,
    clock=lambda: datetime.now(UTC),
) -> tuple[tuple[str, str], ...]:
    """`(tag_key, tag_name)` que faltan o vencieron en la caché compartida, en el orden de `wanted_tags`."""
    state = await state_store.read_state(user_id)
    # La bandera `needs_tag_fill` sólo gobierna el relleno; las etiquetas del Genre mix se piden con cualquier demanda.
    if state.demand == DEMAND_NONE:
        return ()
    profile, snapshot = await load_snapshot(user_id, profile_store=profile_store, snapshot_store=snapshot_store)
    # Mismo plan que el turno, descontando las muertas: así la demanda ve los mismos mixes que se van a rellenar.
    planned = (await settle_plan(profile, snapshot, memory_store)).planned
    needs_fill = {
        mix.ref
        for mix in planned
        if state.needs_tag_fill
        and mix.ref[0] in (DAILY, DISCOVERY)
        and snapshot.progress.get(mix.ref, _NEVER_PUBLISHED).filled < TAG_FILL_UP_TO
    }
    # Sólo Last.fm: la demanda es qué etiquetas pedirle a Last.fm, no qué material hay ya de otro proveedor.
    artist_tags = await tag_store.artist_tags([seed.artist_key for seed in profile.seeds], readable=(LASTFM,))
    # Candidatos al tope de Genre aunque aún no estén planificados (les falta material, que llega al pedir su etiqueta).
    genre_candidates = select_genre_tags(profile, artist_tags)[:GENRE_MIX_MAX]
    tag_keys = sorted({tag.tag_key for tags in artist_tags.values() for tag in tags})
    tag_cache = await tag_store.cache_state(tag_keys)
    return wanted_tags(
        profile, planned, needs_fill, artist_tags, tag_cache, now=clock(), current_version=NORMALIZER_VERSION,
        genre_candidates=genre_candidates,
    )
