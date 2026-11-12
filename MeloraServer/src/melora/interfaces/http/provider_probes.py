"""Las llamadas del Test de proveedor (M24b S4, `m24b-instance.md` §2.4). Solo el lado API.

Cada sonda hace **una** llamada de solo lectura por el adaptador existente y devuelve solo una clase de
resultado: nunca la URL, el cuerpo del proveedor ni un id. No escriben en base, no informan al planificador
(`report_outcome`) ni gastan cupo de un usuario. No se prueba la extracción de audio de yt-dlp: es la que
alimenta el freno y forzarla bajo demanda podría empeorarlo.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from melora.lastfm.gate import (
    CODE_BAD_SIGNATURE,
    CODE_INVALID_KEY,
    CODE_RATE_LIMIT,
    CODE_SUSPENDED,
    LastFmGate,
)
from melora.providers.catalog import MusicCatalogProvider, SearchKind
from melora.providers.errors import ProviderError, RateLimited, UpstreamChanged, UpstreamUnavailable
from melora.providers.lastfm_client import LastFmError
from melora.providers.playlist_import import ImportErrorCode, PlaylistHead, PlaylistImportError, RetrievalPath

logger = logging.getLogger(__name__)

#: `auth.getToken` con una clave que Last.fm no reconoce. No escribe la puerta (`stop_reason_for` no lo mapea).
CODE_AUTH_FAILED: Final = 4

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
    if head.retrieval_path is RetrievalPath.EMBED_FALLBACK:
        # El adaptador cae en silencio al embed cuando falla la vía principal; la lectura sale bien pero las
        # importaciones grandes se degradarían, así que no es un «ok».
        return ProbeOutcome("failed", "provider_changed")
    return OK if head.sample else ProbeOutcome("failed", "unexpected_response")


#: Traducción de los códigos de Last.fm a motivos del Test (§2.4). El 4 solo llega con `auth.getToken`.
_LASTFM_REASONS: Final = {
    CODE_INVALID_KEY: "invalid_key",
    CODE_AUTH_FAILED: "invalid_key",
    CODE_BAD_SIGNATURE: "bad_signature",
    CODE_SUSPENDED: "suspended",
    CODE_RATE_LIMIT: "rate_limited",
}


async def probe_lastfm(get_token: Callable[[], str], gate: LastFmGate) -> ProbeOutcome:
    """`auth.getToken` firmado. Escribe en la puerta como cualquier otra llamada (ADR-0034, D-359.5).

    El token se descarta sin guardarlo. Un éxito no levanta paradas ni cierra el disyuntor.
    """
    try:
        await asyncio.to_thread(get_token)
    except LastFmError as error:
        await _record_in_gate(gate, error)
        if error.error_code is None:
            return ProbeOutcome("failed", "unreachable")
        return ProbeOutcome("failed", _LASTFM_REASONS.get(error.error_code, "unexpected_response"))
    return OK


async def _record_in_gate(gate: LastFmGate, error: LastFmError) -> None:
    """13 con `getToken` es la misma confirmación que la sonda del worker (DM-13): para `bad_signature`."""
    try:
        if error.error_code == CODE_BAD_SIGNATURE:
            await gate.record_signature_stop()
        else:
            await gate.record_auth_failure(error)
    except Exception as write_error:  # noqa: BLE001 - el resultado del Test se da igualmente
        logger.error("admin.provider_test lastfm gate_write_failed (%s)", type(write_error).__name__)
