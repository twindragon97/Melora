"""Qué proveedores del grafo se piden y cuáles se leen, por capacidad. Cálculo puro, sin SQL.

`fetchable` lo usa el worker (a quién pedir datos); `readable` lo usa el motor (de qué filas leer).
Last.fm se lee exactamente cuando se puede pedir: sin clave, con Pro requerido o con parada, sus filas
guardadas no se usan. ListenBrainz se lee siempre: sus datos son públicos y la caducidad de las filas la
filtra el SQL, no esta función.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from melora.lastfm.gate import GateState

LASTFM = "lastfm"
LISTENBRAINZ = "listenbrainz"

#: Orden fijo de proveedores: el motor intercala por él. Debe coincidir con el CHECK de la migración.
GRAPH_PROVIDERS = ("lastfm", "listenbrainz")

SIMILAR_ARTISTS = "similar_artists"
ARTIST_TAGS = "artist_tags"
ARTIST_TOP_TRACKS = "artist_top_tracks"
TAG_TRACKS = "tag_tracks"
TRACK_DURATION = "track_duration"

GRAPH_CAPABILITIES = (SIMILAR_ARTISTS, ARTIST_TAGS, ARTIST_TOP_TRACKS, TAG_TRACKS, TRACK_DURATION)

#: ListenBrainz sirve el material por artista sólo con token; el resto de capacidades es público.
_LISTENBRAINZ_TOKEN_CAPABILITIES = (ARTIST_TOP_TRACKS,)


@dataclass(frozen=True, slots=True)
class GraphProviderInputs:
    lastfm_key_configured: bool
    lastfm_pro_required: bool
    lastfm_stopped: bool
    listenbrainz_token_configured: bool
    #: Capacidades de ListenBrainz con un fallo sostenido: no se piden, pero sus filas guardadas se leen.
    listenbrainz_failing_capabilities: frozenset[str] = frozenset()
    lastfm_has_readable_rows: bool = False
    listenbrainz_has_readable_rows: bool = False
    #: Sin lector de ListenBrainz no hay a quién pedirle nada: no cuenta como proveedor pedible.
    listenbrainz_reader_enabled: bool = False


@dataclass(frozen=True, slots=True)
class GraphProviderAccess:
    """Capacidad -> proveedores, siempre en el orden de `GRAPH_PROVIDERS`."""

    fetchable: dict[str, tuple[str, ...]]
    readable: dict[str, tuple[str, ...]]
    has_readable_rows: dict[str, bool]

    def contributes(self, provider: str) -> bool:
        """Un proveedor aporta si se le puede pedir alguna capacidad o si tiene filas legibles."""
        asks_something = any(provider in providers for providers in self.fetchable.values())
        return asks_something or self.has_readable_rows[provider]


def graph_inputs(
    gate: GateState,
    *,
    lastfm_key_configured: bool,
    listenbrainz_token_configured: bool,
    listenbrainz_failing_capabilities: frozenset[str] = frozenset(),
) -> GraphProviderInputs:
    """Entradas del cálculo a partir de la puerta de Last.fm, las credenciales y la salud de ListenBrainz.

    El worker arranca siempre el lector de ListenBrainz, así que está encendido en cualquier instancia.
    """
    return GraphProviderInputs(
        lastfm_key_configured=lastfm_key_configured,
        lastfm_pro_required=gate.pro_required,
        lastfm_stopped=gate.is_stopped,
        listenbrainz_token_configured=listenbrainz_token_configured,
        listenbrainz_failing_capabilities=listenbrainz_failing_capabilities,
        listenbrainz_reader_enabled=True,
    )


def graph_provider_access(inputs: GraphProviderInputs) -> GraphProviderAccess:
    lastfm_available = (
        inputs.lastfm_key_configured and not inputs.lastfm_pro_required and not inputs.lastfm_stopped
    )
    fetchable: dict[str, tuple[str, ...]] = {}
    readable: dict[str, tuple[str, ...]] = {}
    for capability in GRAPH_CAPABILITIES:
        listenbrainz_fetchable = (
            inputs.listenbrainz_reader_enabled
            and capability not in inputs.listenbrainz_failing_capabilities
            and (inputs.listenbrainz_token_configured or capability not in _LISTENBRAINZ_TOKEN_CAPABILITIES)
        )
        fetch_by_provider = {LASTFM: lastfm_available, LISTENBRAINZ: listenbrainz_fetchable}
        read_by_provider = {LASTFM: lastfm_available, LISTENBRAINZ: True}
        fetchable[capability] = tuple(p for p in GRAPH_PROVIDERS if fetch_by_provider[p])
        readable[capability] = tuple(p for p in GRAPH_PROVIDERS if read_by_provider[p])
    return GraphProviderAccess(
        fetchable=fetchable,
        readable=readable,
        has_readable_rows={
            LASTFM: inputs.lastfm_has_readable_rows,
            LISTENBRAINZ: inputs.listenbrainz_has_readable_rows,
        },
    )
