"""Qué pide a Last.fm la semilla de una radio `on_demand` en llenado (M23c S11b, spec m23c-mixes §4.5).

Las pide el bucle de señales, por delante del resto: sin el `similar` y los `top_tracks` de la semilla, y luego los de
sus similares, una radio de un artista que no es semilla del perfil se queda sin material y se cierra «sin grafo».
Con la semilla fría son unas 19 llamadas (§4.5, tabla de latencia): `similar`, `top_tracks` y los de sus similares.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from melora.lastfm.artist_graph import SIMILAR, TOP_TRACKS, GraphSeed, GraphWork
from melora.personalization.generation_turn import load_snapshot
from melora.personalization.radio_on_demand import OnDemandRadio, effective_demand
from melora.personalization.turn_queue import MixProgress


def radio_graph_work(
    radios: Sequence[OnDemandRadio],
    progress: Mapping[tuple[object, ...], MixProgress],
    similar: Mapping[str, Mapping[str, float]],
    similar_names: Mapping[str, str],
) -> tuple[GraphWork, ...]:
    """Primero, de cada radio en llenado, el `similar` y los `top_tracks` de su semilla; después, y una vez conocido
    el grafo, los `top_tracks` de sus similares por `match` descendente. Sin filtrar por caché: eso lo hace el lector.
    """
    filling = [radio for radio in radios if not (state := progress.get(radio.ref)) or not state.full]
    work = [
        GraphWork(GraphSeed(radio.seed.artist_key, radio.seed.name), kind)
        for radio in filling
        for kind in (SIMILAR, TOP_TRACKS)
    ]
    for radio in filling:
        neighbours = sorted(similar.get(radio.seed.artist_key, {}).items(), key=lambda item: (-item[1], item[0]))
        work.extend(
            GraphWork(GraphSeed(key, similar_names[key]), TOP_TRACKS) for key, _ in neighbours if key in similar_names
        )
    return tuple(dict.fromkeys(work))


async def radio_graph_for(user_id: uuid.UUID, *, state_store, profile_store, snapshot_store) -> tuple[GraphWork, ...]:
    """Con la demanda **efectiva** (la guardada puede ser `none` por la carrera de S10), el trabajo de grafo de las radios."""
    # Una consulta barata antes del snapshot completo: casi ningún usuario tiene una radio llenándose (R-sG4).
    if not await state_store.has_filling_radio(user_id):
        return ()
    state = await state_store.read_state(user_id)
    _, snapshot = await load_snapshot(user_id, profile_store=profile_store, snapshot_store=snapshot_store)
    if effective_demand(state.demand, snapshot.progress) == "none":
        return ()
    return radio_graph_work(
        snapshot.on_demand_radios, snapshot.progress, snapshot.similar, snapshot.radio_similar_names
    )
