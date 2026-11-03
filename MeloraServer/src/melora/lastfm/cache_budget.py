"""Presupuesto de las cachés de Last.fm (M23b S16, D-64, ADR-0014 §3.1). Parte pura: sin base de datos.

El objetivo interno es 50 MB por instancia (D-64). Cuando lo desalojable pasa de 40 MB se desaloja; una
categoría compartida sobre su cuota, o el total a 50 MB, congela esa categoría: no se guarda nada nuevo de
ella y se deja de pedir a Last.fm.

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
#: ADR-0014 §3.1: cuota de cada categoría compartida; el perfil (15 MB entre n usuarios) no se congela.
GRAPH_QUOTA_BYTES = 20 * MEGABYTE
CHARTS_QUOTA_BYTES = 5 * MEGABYTE
#: Histéresis: una categoría sobre su cuota se desaloja hasta esta fracción, para no rebotar en el borde.
QUOTA_EVICTION_TARGET = 0.9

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
CATEGORY_QUOTA_BYTES: Mapping[str, int] = {
    CATEGORY_GRAPH: GRAPH_QUOTA_BYTES,
    CATEGORY_CHARTS: CHARTS_QUOTA_BYTES,
}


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


def is_over_quota(
    category: str,
    category_bytes: Mapping[str, int],
    quota_bytes: int = QUOTA_BYTES,
    category_quotas: Mapping[str, int] = CATEGORY_QUOTA_BYTES,
) -> bool:
    """¿Se congela `category`? Sólo `graph` y `charts`, por su cuota o por el tope global (D-64).

    `category_bytes` es lo último medido por categoría; una categoría sin medir cuenta como 0.
    """
    if category not in QUOTA_FROZEN_CATEGORIES:
        return False
    if sum(category_bytes.values()) >= quota_bytes:
        return True
    return category_bytes.get(category, 0) >= category_quotas[category]


def evictable_bytes(source_bytes: Mapping[str, int]) -> int:
    return sum(source_bytes.get(source, 0) for source in EVICTION_ORDER)


def private_bytes(source_bytes: Mapping[str, int]) -> int:
    return sum(size for source, size in source_bytes.items() if source not in EVICTION_ORDER)


def plan_eviction(
    source_bytes: Mapping[str, int], threshold_bytes: int = EVICTION_THRESHOLD_BYTES
) -> tuple[EvictionStep, ...]:
    """Qué desalojar, en qué orden y cuánto, para que lo desalojable baje de `threshold_bytes`.

    Lo privado no cuenta: no se puede desalojar, y contarlo vaciaría la caché compartida en cada pasada sin
    bajar nunca del umbral. Se detiene en cuanto lo previsto basta.
    """
    remaining = evictable_bytes(source_bytes) - threshold_bytes
    steps: list[EvictionStep] = []
    for source in EVICTION_ORDER:
        if remaining <= 0:
            break
        take = min(remaining, source_bytes.get(source, 0))
        if take > 0:
            steps.append(EvictionStep(source, take))
            remaining -= take
    return tuple(steps)


def plan_quota_eviction(
    source_bytes: Mapping[str, int],
    category_quotas: Mapping[str, int] = CATEGORY_QUOTA_BYTES,
) -> tuple[EvictionStep, ...]:
    """Desalojo por categoría: la que pasa de su cuota baja hasta `QUOTA_EVICTION_TARGET` de ella.

    Sin esto una categoría congelada por su cuota nunca se vacía: el umbral global (40 MB) no se alcanza con
    20 + 5 MB, nadie más borra esas tablas y la generación se queda esperando datos que no se piden. Dentro de
    cada categoría se respeta `EVICTION_ORDER`. Lo privado no está en ninguna categoría con cuota.
    """
    steps: list[EvictionStep] = []
    for category, quota in category_quotas.items():
        members = [s for s in EVICTION_ORDER if CATEGORY_OF_SOURCE[s] == category]
        remaining = sum(source_bytes.get(s, 0) for s in members) - int(quota * QUOTA_EVICTION_TARGET)
        if sum(source_bytes.get(s, 0) for s in members) < quota:
            continue
        for source in members:
            if remaining <= 0:
                break
            take = min(remaining, source_bytes.get(source, 0))
            if take > 0:
                steps.append(EvictionStep(source, take))
                remaining -= take
    return tuple(steps)
