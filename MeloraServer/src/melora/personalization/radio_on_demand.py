"""Lógica pura de la radio bajo demanda en el worker (M23c S11, spec m23c-mixes §4.5 y §4.7).

Sin base, sin red y sin reloj. La fila la crea `radio_request` (S10); aquí sólo se decide qué pistas propone el worker,
cuándo se publica y cuándo se da por perdida.

- Publica a `RADIO_ON_DEMAND_MIN_PUBLISH` (5) pistas y sigue llenando hasta `RADIO_ON_DEMAND_TARGET` (50).
- La radio empieza por la pista de entrada (posición 1), que ya está en catálogo y no gasta resolución.
- Sin grafo tras `RADIO_ON_DEMAND_GIVE_UP_TURNS` turnos contados desde que el grafo de la semilla es conocido
  (`decide_turn_end`, `unread_graph_refs`), la fila se queda con 0 ítems e `is_filling = false`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from melora.personalization.mix_models import MixKind, MixOrigin
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.radio_mix import TopTracks, select_radio_mix
from melora.personalization.scoring import SimilarGraph

if TYPE_CHECKING:
    from melora.personalization.turn_queue import MixProgress

TrackId = uuid.UUID

RADIO_ON_DEMAND_MIN_PUBLISH = 5
RADIO_ON_DEMAND_TARGET = 50
#: Candidatos por encima del objetivo: no todos resolverán.
RADIO_ON_DEMAND_CANDIDATE_MARGIN = 10
RADIO_ON_DEMAND_IDLE_TTL = timedelta(days=30)
#: Turnos del ciclo tras los que una radio sin material suficiente se da por perdida.
RADIO_ON_DEMAND_GIVE_UP_TURNS = 4


@dataclass(frozen=True, slots=True)
class OnDemandRadio:
    ref: tuple[str, int, str, str]
    seed: Seed
    #: Pista de entrada (primera de la radio) si se entró desde una pista o un álbum.
    entry_key: TrackKey | None = None


def choose_album_entry_track(
    album_tracks: Sequence[tuple[TrackId, int]],
) -> TrackId | None:
    """La pista de entrada de una radio pedida desde un álbum (m23c §4.5).

    `album_tracks` viene en orden de posición (disco, pista) con las escuchas del usuario de cada una; con el
    historial apagado, o sin escuchas, todas valen 0. Gana la más escuchada y, en empate, la primera por posición
    (`max` conserva el primero que encuentra).
    """
    if not album_tracks:
        return None
    return max(album_tracks, key=lambda item: item[1])[0]


def is_on_demand(ref: Sequence[object]) -> bool:
    return len(ref) == 4 and ref[0] == MixKind.RADIO.value and ref[2] == MixOrigin.ON_DEMAND.value


def select_on_demand_radio(
    profile: Profile,
    radio: OnDemandRadio,
    similar: SimilarGraph,
    top_tracks: TopTracks,
    *,
    excluded: Collection[TrackKey] = frozenset(),
) -> tuple[TrackKey, ...]:
    """Las pistas candidatas de la radio, en orden y con la de entrada la primera.

    Sin `recent_tracks` ni solape: la radio la pide el usuario (§4.6) y reenviar la lista entera cada turno es lo
    que permite al publicador añadir sólo lo que falta.
    """
    tracks = select_radio_mix(
        profile, radio.seed, similar, top_tracks,
        excluded=excluded, target=RADIO_ON_DEMAND_TARGET + RADIO_ON_DEMAND_CANDIDATE_MARGIN,
    )
    if radio.entry_key is None:
        return tracks
    return (radio.entry_key, *(track for track in tracks if track != radio.entry_key))


def radio_is_stale(next_due_at: datetime, *, item_count: int, is_filling: bool, now: datetime) -> bool:
    """Si pedir la radio otra vez debe regenerarla.

    Es la regla única: la API la evalúa al recibir la petición y el worker (`radio_regeneration_requested`) la
    reevalúa con la hora de esa petición. `next_due_at <= now` es el plazo del publicador, ya con su jitter. Una radio
    vacía y no en llenado es la cerrada sin material («Not enough music»): se reintenta aunque aún no le toque.
    """
    if next_due_at <= now:
        return True
    return is_closed_without_material(item_count=item_count, is_filling=is_filling)


def is_closed_without_material(*, item_count: int, is_filling: bool) -> bool:
    """La radio cerrada sin material («Not enough music»): 0 ítems e `is_filling = false`.

    Pedirla otra vez debe devolverla a «en llenado» (R-sR1): sin `is_filling` el worker no la trata como radio sin
    construir y el cliente sigue pintando «Not enough music».
    """
    return item_count == 0 and not is_filling


def radio_regeneration_requested(
    *,
    next_due_at: datetime,
    generated_at: datetime,
    last_requested_at: datetime,
    item_count: int,
    is_filling: bool,
) -> bool:
    """Si la radio `on_demand` está vencida y la pidieron de nuevo después de generarse (R-sA4/R-sA5/R-sG5).

    La radio no se regenera sola: sólo cuando una petición la encontró vieja según `radio_is_stale`, que es lo que
    se reevalúa aquí con la hora de la última petición. Una petición anterior a la generación ya está atendida.
    """
    if last_requested_at <= generated_at:
        return False
    return radio_is_stale(next_due_at, item_count=item_count, is_filling=is_filling, now=last_requested_at)


def is_unbuilt_radio(ref: Sequence[object], progress: Mapping[object, MixProgress]) -> bool:
    """Una radio `on_demand` que existe, se está llenando y aún no tiene ninguna pista (el cliente pinta «Building»)."""
    state = progress.get(tuple(ref))
    return is_on_demand(ref) and state is not None and not state.full and state.filled == 0


def is_partial_radio(ref: Sequence[object], progress: Mapping[object, MixProgress]) -> bool:
    """Una radio `on_demand` que se está llenando (`is_filling`) y aún no llega al objetivo, con o sin pistas.

    `RADIO_ON_DEMAND_TARGET` es lo que devuelve `turn_queue.target_items` para una `on_demand`; no se llama a esa
    función porque `turn_queue` ya importa este módulo.
    """
    state = progress.get(tuple(ref))
    return is_on_demand(ref) and state is not None and not state.full and state.filled < RADIO_ON_DEMAND_TARGET


def has_partial_radio(progress: Mapping[tuple[object, ...], MixProgress]) -> bool:
    return any(is_partial_radio(ref, progress) for ref in progress)


def effective_demand(demand: str, progress: Mapping[tuple[object, ...], MixProgress]) -> str:
    """`filling` si el usuario tiene una radio a medio llenar aunque su demanda sea `none`.

    Cubre la carrera de S10 y cualquier otro pisado de la demanda (`record_turn` escribe sin comprobar). Una radio
    cerrada sin grafo tiene `is_filling = false` y una llena también, así que ninguna de las dos reclama.
    """
    if demand == "none" and has_partial_radio(progress):
        return "filling"
    return demand


def radio_is_done(
    *, count: int, min_items: int, target: int, fully_decided: bool, cycle_turns_after: int, graph_known: bool
) -> bool:
    """La radio ya no necesita más turnos: llena, con lo que hay decidido o sin material tras sus turnos.

    El abandono por turnos sólo vale con el grafo de la semilla leído (`graph_known`): los turnos del ciclo también
    los suman otros mixes, y una radio fría no puede heredarlos antes de que Last.fm la haya leído (R-sG2).
    """
    if count >= target:
        return True
    if fully_decided and count >= min_items:
        return True
    return graph_known and cycle_turns_after >= RADIO_ON_DEMAND_GIVE_UP_TURNS
