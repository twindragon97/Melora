"""Readiness de personalización (M23a S9, spec m23a-signals §7, DM-2, DM-3, DM-8, DM-11; ADR-0014 §4).

Función pura: sin SQL, reloj ni red. Recibe recuentos, sin nombres de artista ni de pista, y devuelve
el estado del motor, el que se publica, el desglose y la histéresis. El evaluador (S10) lee las
filas y llama aquí.

Todos los pesos, objetivos y umbrales son hipótesis de partida sin datos (ADR-0014 §4.2): viven en
`ReadinessConfig`, no dispersos.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

INSUFFICIENT = "insufficient"
WARMING = "warming"
READY = "ready"
_STATE_RANK = {INSUFFICIENT: 0, WARMING: 1, READY: 2}

ARTIST_BREADTH = "artist_breadth"
AFFINITY_DEPTH = "affinity_depth"
EXPLICIT_PREFERENCE = "explicit_preference"
TEMPORAL_RECENCY = "temporal_recency"
EXPANDABILITY = "expandability"
TAG_COVERAGE = "tag_coverage"

#: Una seguida pesa como 3 escuchas (spec §7.2).
FOLLOWED_ARTIST_WEIGHT = 3
AFFINITY_TOP_ARTISTS = 5


@dataclass(frozen=True, slots=True)
class ReadinessConfig:
    # (peso, objetivo) por dimensión: ADR-0014 §4.1.
    weight_artist_breadth: float = 20
    weight_affinity_depth: float = 20
    weight_explicit_preference: float = 15
    weight_temporal_recency: float = 15
    weight_expandability: float = 20
    weight_tag_coverage: float = 10
    target_artist_breadth: float = 15
    target_affinity_depth: float = 25
    target_explicit_preference: float = 10
    target_temporal_recency: float = 20
    target_expandability: float = 0.6
    target_tag_coverage: float = 0.5
    #: Peso mínimo para que un artista cuente en `artist_breadth`.
    noise_floor: int = 3
    warming_threshold: float = 35
    ready_threshold: float = 65
    hysteresis: float = 5
    #: Evaluaciones seguidas por debajo para bajar de estado.
    demotion_evals: int = 2
    min_expandability_fraction: float = 0.30
    min_distinct_seed_artists: int = 5
    min_positive_dimensions: int = 4
    #: Las "10 semillas" de las fracciones (`seed_probe_count`).
    seed_probe_count: int = 10


@dataclass(frozen=True, slots=True)
class ArtistCounts:
    """Recuentos de un artista. Sin clave ni nombre: la unión por clave la hace el evaluador."""

    lastfm_overall_playcount: int = 0
    lastfm_month_playcount: int = 0
    lastfm_recent_plays_30d: int = 0
    local_listens: int = 0
    #: Loved y likes de este artista, ya unidos por `(artist_key, title_key)`.
    explicit_count: int = 0
    is_followed: bool = False


@dataclass(frozen=True, slots=True)
class ReadinessInputs:
    is_linked: bool
    #: DM-11: al menos una fila de señal de Last.fm.
    has_lastfm_signal: bool
    #: `Use my history`. Apagado sólo ignora `listen` (D-304.2); nada se borra.
    use_listening_history: bool
    artists: Sequence[ArtistCounts]
    #: `loved ∪ likes` por `(artist_key, title_key)`, ya unidos.
    explicit_items: int
    lastfm_recent_total: int
    local_listens_30d: int
    seeds_with_enough_similars: int
    seeds_with_enough_tags: int
    distinct_seed_artists: int
    #: Estado previo del motor y evaluaciones seguidas por debajo. `None` = primera evaluación.
    previous_engine_state: str | None = None
    previous_below_threshold_evals: int = 0
    #: DM-22: sólo con un mix publicado el motor `ready` se publica como `ready`.
    has_published_mix: bool = False


@dataclass(frozen=True, slots=True)
class DimensionScore:
    name: str
    observed: float
    target: float
    score: float  # min(1, observed / target)
    weight: float

    @property
    def contribution(self) -> float:
        return self.weight * self.score


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    engine_state: str
    published_state: str
    reason_code: str
    coverage: float
    dimensions: tuple[DimensionScore, ...]
    below_threshold_evals: int
    #: Prerrequisitos duros incumplidos, para explicar por qué no arranca (S15).
    failed_prerequisites: tuple[str, ...]


def evaluate_readiness(inputs: ReadinessInputs, config: ReadinessConfig = ReadinessConfig()) -> ReadinessResult:
    dimensions = compute_dimensions(inputs, config)
    coverage = sum(dimension.contribution for dimension in dimensions)

    if not inputs.is_linked:
        return ReadinessResult(INSUFFICIENT, INSUFFICIENT, "not_linked", coverage, dimensions, 0, ("not_linked",))

    failed = failed_prerequisites(inputs, dimensions, config)
    raw_state = _state_for(coverage, not failed, config, margin=0)
    held_state = _state_for(coverage, not failed, config, margin=config.hysteresis)
    engine_state, below_evals = _apply_hysteresis(
        raw_state, held_state, inputs.previous_engine_state, inputs.previous_below_threshold_evals, config
    )
    published_state, reason_code = publish(engine_state, inputs.has_published_mix)
    return ReadinessResult(engine_state, published_state, reason_code, coverage, dimensions, below_evals, failed)


def publish(engine_state: str, has_published_mix: bool) -> tuple[str, str]:
    """DM-22 (retira DM-2 y DM-3): `ready` sale sólo con un mix publicado; sin él, `warming` pendiente."""
    if engine_state == READY:
        if has_published_mix:
            return READY, "ready"
        return WARMING, "initial_generation_pending"
    if engine_state == WARMING:
        return WARMING, "warming"
    return INSUFFICIENT, "insufficient_signals"


def artist_weight(artist: ArtistCounts, use_listening_history: bool) -> int:
    """DM-8: `max`, no suma, porque la misma escucha puede estar en Last.fm y en Melora."""
    local_listens = artist.local_listens if use_listening_history else 0
    plays = max(
        artist.lastfm_overall_playcount, artist.lastfm_month_playcount, artist.lastfm_recent_plays_30d, local_listens
    )
    return plays + artist.explicit_count + (FOLLOWED_ARTIST_WEIGHT if artist.is_followed else 0)


def compute_dimensions(inputs: ReadinessInputs, config: ReadinessConfig) -> tuple[DimensionScore, ...]:
    weighted = [(artist, artist_weight(artist, inputs.use_listening_history)) for artist in inputs.artists]
    weights = sorted((weight for _, weight in weighted), reverse=True)
    breadth = sum(
        1
        for artist, weight in weighted
        if weight >= config.noise_floor or artist.is_followed or artist.explicit_count >= 1
    )
    local_30d = inputs.local_listens_30d if inputs.use_listening_history else 0
    seeds = max(config.seed_probe_count, 1)
    return (
        _dimension(ARTIST_BREADTH, breadth, config.target_artist_breadth, config.weight_artist_breadth),
        _dimension(
            AFFINITY_DEPTH, sum(weights[:AFFINITY_TOP_ARTISTS]), config.target_affinity_depth, config.weight_affinity_depth
        ),
        _dimension(
            EXPLICIT_PREFERENCE, inputs.explicit_items, config.target_explicit_preference, config.weight_explicit_preference
        ),
        _dimension(
            TEMPORAL_RECENCY,
            max(inputs.lastfm_recent_total, local_30d),
            config.target_temporal_recency,
            config.weight_temporal_recency,
        ),
        _dimension(
            EXPANDABILITY, inputs.seeds_with_enough_similars / seeds, config.target_expandability, config.weight_expandability
        ),
        _dimension(TAG_COVERAGE, inputs.seeds_with_enough_tags / seeds, config.target_tag_coverage, config.weight_tag_coverage),
    )


def failed_prerequisites(
    inputs: ReadinessInputs, dimensions: Sequence[DimensionScore], config: ReadinessConfig
) -> tuple[str, ...]:
    by_name = {dimension.name: dimension for dimension in dimensions}
    failed: list[str] = []
    if not inputs.has_lastfm_signal:
        failed.append("lastfm_signal")
    if by_name[EXPANDABILITY].observed < config.min_expandability_fraction:
        failed.append("expandability_fraction")
    if inputs.distinct_seed_artists < config.min_distinct_seed_artists:
        failed.append("distinct_seed_artists")
    if sum(1 for dimension in dimensions if dimension.observed > 0) < config.min_positive_dimensions:
        failed.append("positive_dimensions")
    return tuple(failed)


def _dimension(name: str, observed: float, target: float, weight: float) -> DimensionScore:
    return DimensionScore(name, observed, target, min(1.0, observed / target), weight)


def _state_for(coverage: float, prerequisites_met: bool, config: ReadinessConfig, margin: float) -> str:
    if not prerequisites_met:
        return INSUFFICIENT
    if coverage >= config.ready_threshold - margin:
        return READY
    if coverage >= config.warming_threshold - margin:
        return WARMING
    return INSUFFICIENT


def _apply_hysteresis(
    raw_state: str, held_state: str, previous: str | None, previous_below_evals: int, config: ReadinessConfig
) -> tuple[str, int]:
    """Subir es inmediato; bajar exige caer bajo `umbral - histéresis` `demotion_evals` veces seguidas."""
    if previous is None or _STATE_RANK[raw_state] >= _STATE_RANK[previous]:
        return raw_state, 0
    if _STATE_RANK[held_state] >= _STATE_RANK[previous]:
        return previous, 0
    below_evals = previous_below_evals + 1
    if below_evals >= config.demotion_evals:
        return held_state, 0
    return previous, below_evals
