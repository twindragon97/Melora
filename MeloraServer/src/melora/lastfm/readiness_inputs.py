"""Parte pura del evaluador de readiness.

Aquí no hay SQL: el almacén (`readiness_store.py`) lee filas y este módulo las une por clave de artista,
sin doble cuenta, y decide el plazo de la siguiente evaluación. Sólo hay claves normalizadas y recuentos.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from melora.lastfm.readiness_policy import ArtistCounts

#: Cadencia de evaluación una vez hecho el barrido inicial.
EVALUATION_INTERVAL = timedelta(hours=6)

#: Cadencia mientras haya semillas con grafo por llegar y el motor esté `insufficient`.
PENDING_SEEDS_EVALUATION_INTERVAL = timedelta(minutes=15)


def union_explicit(
    loved: Iterable[tuple[str, str]], likes: Iterable[tuple[str, str]]
) -> set[tuple[str, str]]:
    """`loved ∪ likes` por `(artist_key, title_key)`: la misma pista en los dos lados cuenta una vez."""
    return {*loved, *likes}


def merge_artist_counts(
    *,
    overall: Mapping[str, int],
    month: Mapping[str, int],
    recent_30d: Mapping[str, int],
    local_listens: Mapping[str, int],
    explicit: Iterable[tuple[str, str]],
    followed: Iterable[str],
) -> list[ArtistCounts]:
    """Un `ArtistCounts` por clave de artista, a partir de cualquiera de las fuentes.

    Last.fm y las escuchas locales van en campos distintos: `artist_weight` toma el `max` y por eso
    aquí nunca se suman. Los loved y likes ya unidos se cuentan por artista.
    """
    explicit_per_artist: dict[str, int] = {}
    for artist_key, _title_key in explicit:
        explicit_per_artist[artist_key] = explicit_per_artist.get(artist_key, 0) + 1
    followed_keys = set(followed)
    keys = {*overall, *month, *recent_30d, *local_listens, *explicit_per_artist, *followed_keys}
    return [
        ArtistCounts(
            lastfm_overall_playcount=overall.get(key, 0),
            lastfm_month_playcount=month.get(key, 0),
            lastfm_recent_plays_30d=recent_30d.get(key, 0),
            local_listens=local_listens.get(key, 0),
            explicit_count=explicit_per_artist.get(key, 0),
            is_followed=key in followed_keys,
        )
        for key in sorted(keys)
    ]


def has_pending_seeds(engine_state: str, *, pending: int) -> bool:
    """Aún puede llegar grafo y el motor está `insufficient`. Desde `insufficient` no se baja, así que acelerar
    la cadencia no adelanta ninguna degradación (en `warming` sí lo haría, por la histéresis)."""
    return engine_state == "insufficient" and pending > 0


def next_eval_at(now: datetime, *, seeds_pending: bool = False) -> datetime:
    """Siguiente plazo: 6 h, o 15 min si quedan semillas pendientes y el motor está `insufficient`
    (el grafo se llena en minutos y no hay que esperar 6 h para verlo). Evaluar en cada turno hasta el
    barrido inicial lo cumple `evaluate_if_due` con `reads_made`; un `next_eval_at` ya vencido durante el
    barrido haría que un turno sin llamadas evaluara en cada ciclo, y es además lo que distingue el
    adelanto explícito (`PUT settings`) de lo habitual."""
    return now + (PENDING_SEEDS_EVALUATION_INTERVAL if seeds_pending else EVALUATION_INTERVAL)


def published_pair_changed(previous: tuple[str, str], current: tuple[str, str]) -> bool:
    """`NOTIFY` sólo si cambia lo publicado `(estado, reason_code)`, no el estado del motor."""
    return previous != current


@dataclass(frozen=True, slots=True)
class SweepFacts:
    """Lo que hace falta para decidir si el barrido inicial terminó."""

    top_artists_read: bool
    seeds_total: int
    seeds_probed: int


def initial_sweep_done(facts: SweepFacts) -> bool:
    """Las semillas disponibles (hasta 10) están sondeadas, o ya no queda ninguna por sondear.

    Con cero semillas sólo vale si los `top_artists` ya se leyeron: antes de eso no hay semillas porque
    aún no se ha leído nada, no porque no queden.
    """
    return facts.top_artists_read and facts.seeds_probed >= facts.seeds_total
