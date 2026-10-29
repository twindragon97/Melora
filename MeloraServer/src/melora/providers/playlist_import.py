"""Puerto de importación de playlists externas y su modelo normalizado (M20, S3).

Nada de lo que hay aquí nombra al proveedor concreto: el resto de MeloraServer
consume `PlaylistImportResult` y captura `PlaylistImportError`, y no ve ni
rutas, ni claves, ni cabeceras del origen (D-40, ADR-0002).

La señal más importante es `INCOMPLETE_RESULT`: una lectura cortada **falla
entera** (D-283.5). Nunca se devuelve una playlist recortada como si fuera
completa.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from melora.providers.errors import ProviderError


class ImportErrorCode(StrEnum):
    URL_UNSUPPORTED = "url_unsupported"
    NOT_FOUND = "not_found"
    #: Falta el script de estado de la página o ninguna ruta de la entidad resuelve.
    EMBED_SHAPE_CHANGED = "embed_shape_changed"
    TOKEN_NOT_FOUND = "token_not_found"
    TOKEN_REJECTED = "token_rejected"
    PERSISTED_QUERY_NOT_FOUND = "persisted_query_not_found"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    INCOMPLETE_RESULT = "incomplete_result"
    TOO_LARGE = "too_large"
    #: Un ítem o una respuesta no encaja con la forma conocida (DM-7): nunca se omite en silencio.
    PROVIDER_CHANGED = "provider_changed"
    REDIRECT_REJECTED = "redirect_rejected"


class PlaylistImportError(ProviderError):
    """Fallo de una lectura. Lleva sólo el código: ni token, ni URL, ni títulos."""

    def __init__(self, code: ImportErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


class Completeness(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"


class RetrievalPath(StrEnum):
    GRAPHQL = "graphql"
    EMBED_FALLBACK = "embed_fallback"


@dataclass(frozen=True, slots=True)
class ImportedTrack:
    #: Índice entre las pistas leídas (0..n-1), en el orden del origen; los omitidos no cuentan.
    position: int
    title: str
    artists: tuple[str, ...]
    album: str | None
    duration_ms: int | None
    explicit: bool
    source_track_id: str
    source_uri: str


@dataclass(frozen=True, slots=True)
class PlaylistHead:
    """Cabecera y primera página: lo que necesita la vista previa."""

    source_id: str
    name: str
    name_truncated: bool
    description: str | None
    description_truncated: bool
    owner_name: str | None
    declared_total: int
    #: Sólo lo visto en la primera página.
    skipped_local: int
    skipped_episode: int
    is_personalized_mix: bool
    sample: tuple[ImportedTrack, ...]
    retrieval_path: RetrievalPath


@dataclass(frozen=True, slots=True)
class AlbumHead:
    """Lo que el enlace de álbum necesita para buscarlo en otro catálogo: nombre y artistas.

    Sin nº de pistas: la búsqueda del catálogo destino (`AlbumRef`) no lo devuelve, así que no habría
    contra qué compararlo.
    """

    source_id: str
    name: str
    artists: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlaylistImportResult:
    source: str
    source_id: str
    name: str
    name_truncated: bool
    description: str | None
    description_truncated: bool
    owner_name: str | None
    revision_id: str | None
    declared_total: int
    tracks: tuple[ImportedTrack, ...]
    skipped_local: int
    skipped_episode: int
    is_personalized_mix: bool
    completeness: Completeness
    retrieval_path: RetrievalPath
    pages_read: int
    fetched_at: datetime = field(compare=False)


class PlaylistImportProvider(Protocol):
    async def read_playlist_head(self, source_id: str) -> PlaylistHead: ...

    async def read_playlist(self, source_id: str) -> PlaylistImportResult: ...

    async def read_album(self, source_id: str) -> AlbumHead: ...

    async def read_track(self, source_id: str) -> ImportedTrack: ...  # enlace de canción (S8)
