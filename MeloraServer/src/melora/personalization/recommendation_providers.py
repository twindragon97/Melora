"""Qué proveedores de recomendaciones ve un usuario y en qué estado. Cálculo puro, sin SQL.

La vista es deliberadamente pobre: id, estado y capacidades. No lleva salud detallada (rachas de fallos,
motivos) ni nada de las credenciales de la instancia.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from melora.personalization.graph_provider_access import (
    GRAPH_CAPABILITIES,
    LASTFM,
    LISTENBRAINZ,
    GraphProviderInputs,
    graph_provider_access,
)

STATE_ACTIVE = "active"
STATE_PAUSED = "paused"
STATE_UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class RecommendationProvider:
    id: str
    state: str
    capabilities: tuple[str, ...]


def recommendation_providers(inputs: GraphProviderInputs) -> tuple[RecommendationProvider, ...]:
    """Last.fm sólo si hay clave; ListenBrainz siempre, porque no necesita cuenta."""
    access = graph_provider_access(inputs)
    providers: list[RecommendationProvider] = []
    if inputs.lastfm_key_configured:
        providers.append(_lastfm(inputs, access.readable))
    providers.append(_listenbrainz(inputs, access.fetchable))
    return tuple(providers)


def _capabilities_of(provider: str, by_capability: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    return tuple(capability for capability in GRAPH_CAPABILITIES if provider in by_capability[capability])


def _lastfm(inputs: GraphProviderInputs, readable: dict[str, tuple[str, ...]]) -> RecommendationProvider:
    capabilities = _capabilities_of(LASTFM, readable)
    if capabilities:
        return RecommendationProvider(LASTFM, STATE_ACTIVE, capabilities)
    # Pro requerido es una pausa que se levanta sola; una parada (clave rechazada o suspendida) no.
    state = STATE_PAUSED if inputs.lastfm_pro_required and not inputs.lastfm_stopped else STATE_UNAVAILABLE
    return RecommendationProvider(LASTFM, state, ())


def _listenbrainz(inputs: GraphProviderInputs, fetchable: dict[str, tuple[str, ...]]) -> RecommendationProvider:
    """Se ofrece lo que el servidor puede pedirle; sus filas guardadas no cuentan como servicio activo."""
    capabilities = _capabilities_of(LISTENBRAINZ, fetchable)
    if capabilities:
        return RecommendationProvider(LISTENBRAINZ, STATE_ACTIVE, capabilities)
    if inputs.listenbrainz_reader_enabled and inputs.listenbrainz_failing_capabilities:
        return RecommendationProvider(LISTENBRAINZ, STATE_PAUSED, ())
    return RecommendationProvider(LISTENBRAINZ, STATE_UNAVAILABLE, ())


def with_listenbrainz_failures(
    inputs: GraphProviderInputs, failing_capabilities: frozenset[str]
) -> GraphProviderInputs:
    return replace(inputs, listenbrainz_failing_capabilities=failing_capabilities)
