"""Modelos de dominio de la ingesta de escuchas (M8 S2, §2.3 de m8-library)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ListenContextKind(StrEnum):
    """De dónde sonó la pista. Atado por AT-11 a `_LISTEN_CONTEXT_KINDS` de `0031`."""

    ALBUM = "album"
    ARTIST = "artist"
    SEARCH = "search"
    GENRE = "genre"
    PLAYLIST = "playlist"
    LIKED_SONGS = "liked_songs"
    EXTERNAL_ALBUM = "external_album"
    OTHER = "other"


class ListenStatus(StrEnum):
    RECORDED = "recorded"
    DUPLICATE = "duplicate"
    NOT_COUNTED = "not_counted"
    REJECTED = "rejected"


class RejectionReason(StrEnum):
    UNKNOWN_TRACK = "unknown_track"
    FUTURE = "future"
    TOO_OLD = "too_old"
    INVALID_CONTEXT = "invalid_context"


#: Los tres géneros que admite `ck_listen_context_genre`.
LISTEN_GENRES = frozenset({"rock", "metal", "classical"})


@dataclass(frozen=True, slots=True)
class IncomingListen:
    """Una escucha tal como llega del cliente, sin validar.

    `context_ref` es el `id` del contexto: un UUID (en texto) para álbum y
    artista y playlist, el slug para género, y se ignora en búsqueda y otro.
    """

    client_listen_id: uuid.UUID
    track_id: uuid.UUID
    started_at: datetime
    played_ms: int
    duration_ms: int
    context_kind: str
    context_ref: str | None = None
    #: Solo `external_album`: el título del álbum que ve el oyente (D-215).
    context_title: str | None = None


@dataclass(frozen=True, slots=True)
class ListenContext:
    """Contexto ya validado, coherente con `ck_listen_context_coherence`."""

    kind: ListenContextKind
    album_id: uuid.UUID | None = None
    artist_id: uuid.UUID | None = None
    genre: str | None = None
    playlist_id: uuid.UUID | None = None
    external_album_browse_id: str | None = None
    external_album_title: str | None = None


@dataclass(frozen=True, slots=True)
class ListenOutcome:
    client_listen_id: uuid.UUID
    status: ListenStatus
    reason: RejectionReason | None = None
    #: Sólo con `recorded` (DM-20): el outbox de Last.fm se indexa por él.
    listen_id: uuid.UUID | None = None
