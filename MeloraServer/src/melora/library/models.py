"""Tipos del store de playlists (M9 S2)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, StrEnum


@dataclass(frozen=True, slots=True)
class TrackUserState:
    """Estado de la pista para el solicitante (M10 §2.2.4): del par, no de la lista."""

    is_liked: bool
    added_at: datetime | None
    in_library: bool


class WriteStatus(Enum):
    OK = "ok"
    # Inexistente, ajena o borrada: indistinguibles a propósito (§2.2).
    NOT_FOUND = "not_found"
    REVISION_CONFLICT = "revision_conflict"
    UNKNOWN_TRACK = "unknown_track"
    ALREADY_PRESENT = "already_present"
    LIMIT_REACHED = "limit_reached"
    ITEM_NOT_FOUND = "item_not_found"
    INDEX_OUT_OF_RANGE = "index_out_of_range"


@dataclass(frozen=True)
class PlaylistOrigin:
    """De dónde se importó la playlist (0042); la URL se deriva, no se guarda (ADR-0032 §1)."""

    provider: str
    external_id: str
    imported_at: datetime


@dataclass(frozen=True)
class SavedFromMix:
    """De qué mix se copió la playlist (0051): el tipo y la instantánea del título."""

    kind: str
    title: str


@dataclass(frozen=True)
class PlaylistSummary:
    id: uuid.UUID
    name: str
    description: str | None
    #: Sólo filas con pista (spec M20 [DM-2]); las otras van en `unresolved_count`.
    track_count: int
    created_at: datetime
    updated_at: datetime
    revision: int
    unresolved_count: int = 0
    origin: PlaylistOrigin | None = None
    saved_from_mix: SavedFromMix | None = None


@dataclass(frozen=True)
class PlaylistItemRecord:
    item_id: uuid.UUID
    track_id: uuid.UUID
    position: int
    added_at: datetime


class UnresolvedItemStatus(StrEnum):
    """Estado visible de una fila sin pista (spec M20 §1.5)."""

    PENDING = "pending"
    NEEDS_PICK = "needs_pick"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class UnresolvedItemRecord:
    """Fila de playlist sin pista: lo que pinta sale del expediente (`target_*`)."""

    item_id: uuid.UUID
    position: int
    added_at: datetime
    resolution_id: uuid.UUID
    status: UnresolvedItemStatus
    title: str
    artists: list[str]
    album: str | None
    duration_ms: int | None


@dataclass(frozen=True)
class ActiveImport:
    id: uuid.UUID
    state: str
    pending: int
    total: int


@dataclass(frozen=True)
class PlaylistDetail:
    summary: PlaylistSummary
    items: list[PlaylistItemRecord]
    unresolved_items: list[UnresolvedItemRecord] = field(default_factory=list)
    active_import: ActiveImport | None = None


@dataclass(frozen=True)
class PlaylistChanges:
    """Cambios de un PATCH. `description` None con `changes_description` borra."""

    name: str | None = None
    description: str | None = None
    changes_description: bool = False


@dataclass(frozen=True)
class WriteOutcome:
    status: WriteStatus
    revision: int | None = None
    playlist: PlaylistSummary | None = None
    item_id: uuid.UUID | None = None
    position: int | None = None


class PlaylistImportState(StrEnum):
    """Estado del trabajo de importación (`CHECK` de la 0042, `_PLAYLIST_IMPORT_STATES`)."""

    READING = "reading"
    RESOLVING = "resolving"
    FINISHED = "finished"
    FAILED = "failed"


class PlaylistImportFailure(StrEnum):
    """Clase del fallo de una importación (`_PLAYLIST_IMPORT_FAILURES`, spec M20 §1.4)."""

    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    PROVIDER_CHANGED = "provider_changed"
    INCOMPLETE = "incomplete"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    TOO_LARGE = "too_large"
    INTERRUPTED = "interrupted"
