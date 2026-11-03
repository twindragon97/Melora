"""Presupuesto de las cachés de Last.fm (M23b S16, D-64, ADR-0014 §3.1). Parte pura: sin base de datos.

El objetivo interno es 50 MB por instancia (D-64). A 40 MB se desaloja; a 50 MB no se guarda nada
nuevo de las categorías desalojables y se deja de pedir a Last.fm.

Una *fuente* es lo que se mide y se desaloja como una unidad (una tabla con sus hijas en cascada); una
*categoría* es lo que se publica en `lastfm_cache_usage`. Las fuentes privadas (señales y recomendaciones
de un usuario) cuentan para el total pero no están en `EVICTION_ORDER`: no se desalojan nunca.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

#: «MB» se toma como 2**20 bytes: es el lado conservador frente a 10**6 para el tope de 100 MB externo.
MEGABYTE = 1024 * 1024
EVICTION_THRESHOLD_BYTES = 40 * MEGABYTE
QUOTA_BYTES = 50 * MEGABYTE

# Fuentes privadas (nunca se desalojan).
SOURCE_LOVED_SIGNALS = "loved_signals"
SOURCE_OTHER_SIGNALS = "other_signals"
SOURCE_RECOMMENDATION_SETS = "recommendation_sets"
# Fuentes compartidas y desalojables.
SOURCE_TAG_CACHE = "tag_cache"
SOURCE_ARTIST_CACHE = "artist_cache"
SOURCE_TRACK_DURATION = "track_duration"
SOURCE_CANDIDATE_MEMORY = "candidate_memory"

CATEGORY_LOVED = "loved"
CATEGORY_PROFILE = "profile"
CATEGORY_GRAPH = "graph"
CATEGORY_CHARTS = "charts"

CATEGORY_OF_SOURCE: Mapping[str, str] = {
    SOURCE_LOVED_SIGNALS: CATEGORY_LOVED,
    SOURCE_OTHER_SIGNALS: CATEGORY_PROFILE,
    SOURCE_RECOMMENDATION_SETS: CATEGORY_PROFILE,
    SOURCE_ARTIST_CACHE: CATEGORY_GRAPH,
    SOURCE_TRACK_DURATION: CATEGORY_GRAPH,
    SOURCE_CANDIDATE_MEMORY: CATEGORY_GRAPH,
    SOURCE_TAG_CACHE: CATEGORY_CHARTS,
}

#: Orden de desalojo: las listas de etiquetas primero, luego el grafo por artista (`last_used_at`) y por
#: último lo que se rehace con una sola petición: duraciones y memoria de candidatos (`checked_at`).
EVICTION_ORDER = (
    SOURCE_TAG_CACHE,
    SOURCE_ARTIST_CACHE,
    SOURCE_TRACK_DURATION,
    SOURCE_CANDIDATE_MEMORY,
)
#: Categorías a las que la cuota frena. Las privadas nunca se congelan: son lo que el usuario ya tiene.
QUOTA_FROZEN_CATEGORIES = frozenset({CATEGORY_GRAPH, CATEGORY_CHARTS})


@dataclass(frozen=True, slots=True)
class EvictionStep:
    source: str
    #: Bytes que esta fuente debe liberar como mínimo (se desalojan filas enteras, así que puede pasarse).
    bytes_to_free: int


def category_totals(source_bytes: Mapping[str, int]) -> dict[str, int]:
    """Suma por categoría; las cuatro siempre presentes."""
    totals = {CATEGORY_LOVED: 0, CATEGORY_PROFILE: 0, CATEGORY_GRAPH: 0, CATEGORY_CHARTS: 0}
    for source, size in source_bytes.items():
        totals[CATEGORY_OF_SOURCE[source]] += size
    return totals


def is_over_quota(category: str, total_bytes: int, quota_bytes: int = QUOTA_BYTES) -> bool:
    return category in QUOTA_FROZEN_CATEGORIES and total_bytes >= quota_bytes


def plan_eviction(
    source_bytes: Mapping[str, int], threshold_bytes: int = EVICTION_THRESHOLD_BYTES
) -> tuple[EvictionStep, ...]:
    """Qué desalojar, en qué orden y cuánto, para que el total baje de `threshold_bytes`.

    Se detiene en cuanto lo previsto basta; si lo desalojable no alcanza, devuelve todo lo desalojable.
    """
    remaining = sum(source_bytes.values()) - threshold_bytes
    steps: list[EvictionStep] = []
    for source in EVICTION_ORDER:
        if remaining <= 0:
            break
        take = min(remaining, source_bytes.get(source, 0))
        if take > 0:
            steps.append(EvictionStep(source, take))
            remaining -= take
    return tuple(steps)
