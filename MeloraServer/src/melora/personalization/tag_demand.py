"""Qué etiquetas hay que pedir a Last.fm para un usuario (M23b S3b-2, spec m23b-generation §3.6, DM-57, DM-58).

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
from melora.personalization.generation_turn import load_snapshot, plan_for
from melora.personalization.tag_fill import TAG_FILL_UP_TO
from melora.personalization.turn_queue import MixProgress
from melora.personalization.wanted_tags import wanted_tags

_NEVER_PUBLISHED = MixProgress(published=False, filled=0)


async def wanted_tags_for(
    user_id: uuid.UUID, *, state_store, profile_store, snapshot_store, tag_store, clock=lambda: datetime.now(UTC)
) -> tuple[tuple[str, str], ...]:
    """`(tag_key, tag_name)` que faltan o vencieron en la caché compartida, en el orden de `wanted_tags`."""
    state = await state_store.read_state(user_id)
    if state.demand == DEMAND_NONE or not state.needs_tag_fill:
        return ()
    profile, snapshot = await load_snapshot(user_id, profile_store=profile_store, snapshot_store=snapshot_store)
    planned = plan_for(profile, snapshot)
    needs_fill = {
        mix.ref
        for mix in planned
        if mix.ref[0] in (DAILY, DISCOVERY)
        and snapshot.progress.get(mix.ref, _NEVER_PUBLISHED).filled < TAG_FILL_UP_TO
    }
    if not needs_fill:
        return ()
    artist_tags = await tag_store.artist_tags([seed.artist_key for seed in profile.seeds])
    tag_keys = sorted({tag.tag_key for tags in artist_tags.values() for tag in tags})
    tag_cache = await tag_store.cache_state(tag_keys)
    return wanted_tags(
        profile, planned, needs_fill, artist_tags, tag_cache, now=clock(), current_version=NORMALIZER_VERSION
    )
