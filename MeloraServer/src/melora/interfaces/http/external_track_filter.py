"""Filtro único de pistas externas (M7 S13, ADR-0020 §3.2 y D-150/D-153).

Para los candidatos que devuelve el proveedor (`search_tracks`, más adelante
`get_album` o una página de género) y para un usuario, decide qué se pinta como
**pista del catálogo** y qué como **fila externa**. Es la única función que lo
decide: ningún llamador filtra por su cuenta.

1. **`videoType` permitido (D-153).** Lista de permitidos: solo
   `MUSIC_VIDEO_TYPE_ATV` y `MUSIC_VIDEO_TYPE_OMV`. Cualquier otro valor, y también
   un valor ausente o desconocido, queda fuera (ADR-0020 l.106-107): un tipo nuevo
   de YouTube Music no entra por defecto.
2. **Identidad confirmada y visible.** Una pista del servidor sale como local solo
   si algún `track_recording.video_id` coincide **y** cumple «On your server» de
   S11 (`ON_YOUR_SERVER_CONDITION_SQL`: audio `available` o solicitud propia viva).
   Tener `track_recording` no basta: la pista de otro usuario sin audio queda como
   externa (D-150), o su presencia filtraría actividad ajena.
3. **El resto**, fila externa sin `track_id`.

El orden del proveedor se conserva en las dos listas. Una sola consulta para todos
los `video_id`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.visible_tracks import find_visible_catalog_tracks
from melora.providers.catalog import ALLOWED_VIDEO_TYPES, CandidateTrack, ImageRef


@dataclass(frozen=True, slots=True)
class CatalogTrackMatch:
    """Un candidato del proveedor que ya es una pista del catálogo visible."""

    track_id: UUID
    video_id: str


@dataclass(frozen=True, slots=True)
class ExternalTrackRow:
    """Fila externa (§3.1): sin `track_id`, solo lo que dio el proveedor."""

    video_id: str
    title: str
    artists: tuple[str, ...]
    album_title: str | None
    duration_ms: int | None
    explicit: bool
    # Para la carátula (M27 S9a); no sale tal cual en la respuesta.
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True, slots=True)
class SplitTracks:
    catalog: tuple[CatalogTrackMatch, ...]
    external: tuple[ExternalTrackRow, ...]


async def split_external_tracks(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    candidates: Sequence[CandidateTrack],
) -> SplitTracks:
    allowed = [c for c in candidates if c.video_type in ALLOWED_VIDEO_TYPES]
    if not allowed:
        return SplitTracks(catalog=(), external=())

    track_by_video_id = await find_visible_catalog_tracks(
        connection, user_id=user_id, video_ids=[c.video_id for c in allowed]
    )

    catalog: list[CatalogTrackMatch] = []
    external: list[ExternalTrackRow] = []
    for candidate in allowed:
        track_id = track_by_video_id.get(candidate.video_id)
        if track_id is not None:
            catalog.append(CatalogTrackMatch(track_id=track_id, video_id=candidate.video_id))
        else:
            external.append(_external_row(candidate))
    return SplitTracks(catalog=tuple(catalog), external=tuple(external))


def _external_row(candidate: CandidateTrack) -> ExternalTrackRow:
    return ExternalTrackRow(
        video_id=candidate.video_id,
        title=candidate.title,
        artists=tuple(artist.name for artist in candidate.artists),
        album_title=candidate.album_title,
        duration_ms=None if candidate.duration_s is None else candidate.duration_s * 1000,
        explicit=candidate.explicit is True,
        images=candidate.images,
    )
