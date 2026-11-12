"""Las llamadas del Test de proveedor (M24b S4, `m24b-instance.md` §2.4). Solo el lado API.

Cada sonda hace **una** llamada de solo lectura por el adaptador existente y devuelve solo una clase de
resultado: nunca la URL, el cuerpo del proveedor ni un id. No escriben en base, no informan al planificador
(`report_outcome`) ni gastan cupo de un usuario. No se prueba la extracción de audio de yt-dlp: es la que
alimenta el freno y forzarla bajo demanda podría empeorarlo.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from melora.providers.catalog import MusicCatalogProvider, SearchKind
from melora.providers.errors import ProviderError, RateLimited, UpstreamChanged, UpstreamUnavailable
from melora.providers.playlist_import import ImportErrorCode, PlaylistHead, PlaylistImportError

#: Consulta fija y estable. La búsqueda del adaptador no tiene caché propia (la caché de búsqueda vive en
#: `ExternalSearchService`, que aquí no se usa), así que siempre llega al proveedor.
YOUTUBE_TEST_QUERY: Final = "The Beatles Yesterday"
YOUTUBE_TEST_LIMIT: Final = 5

#: «Today's Top Hits»: playlist editorial de Spotify, pública, de id estable desde hace años y que no es una
#: mezcla personalizada (prefijos `37i9dQZF1E`/`37i9dQZEVX`, ver `is_personalized_mix`).
SPOTIFY_TEST_PLAYLIST_ID: Final = "37i9dQZF1DXcBWIGoYBM5M"

_SPOTIFY_REASONS: Final = {
    ImportErrorCode.RATE_LIMITED: "rate_limited",
    ImportErrorCode.UPSTREAM_UNAVAILABLE: "unreachable",
    ImportErrorCode.EMBED_SHAPE_CHANGED: "provider_changed",
    ImportErrorCode.PROVIDER_CHANGED: "provider_changed",
    ImportErrorCode.PERSISTED_QUERY_NOT_FOUND: "provider_changed",
    # La playlist fija es pública: que desaparezca es un cambio del proveedor, no un error del usuario.
    ImportErrorCode.NOT_FOUND: "provider_changed",
}


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    result: str  # "ok" | "failed"
    reason: str | None


OK = ProbeOutcome("ok", None)


async def probe_youtube_music(provider_factory: Callable[[], MusicCatalogProvider]) -> ProbeOutcome:
    try:
        candidates = await provider_factory().search_tracks(
            YOUTUBE_TEST_QUERY, limit=YOUTUBE_TEST_LIMIT, kind=SearchKind.SONGS
        )
    except RateLimited:
        return ProbeOutcome("failed", "rate_limited")
    except UpstreamChanged:
        return ProbeOutcome("failed", "provider_changed")
    except UpstreamUnavailable:
        return ProbeOutcome("failed", "unreachable")
    except ProviderError:
        return ProbeOutcome("failed", "unexpected_response")
    return OK if candidates else ProbeOutcome("failed", "unexpected_response")


async def probe_spotify_import(read_head: Callable[[str], Awaitable[PlaylistHead]]) -> ProbeOutcome:
    try:
        head = await read_head(SPOTIFY_TEST_PLAYLIST_ID)
    except PlaylistImportError as error:
        return ProbeOutcome("failed", _SPOTIFY_REASONS.get(error.code, "unexpected_response"))
    return OK if head.sample else ProbeOutcome("failed", "unexpected_response")
