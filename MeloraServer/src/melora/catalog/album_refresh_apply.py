"""Aplicar la decisión de un refresco de copia de álbum (saved-album-import.md §3.3, «Aplicar»).

Una transacción, sin red, sobre la conexión del llamante y sin `COMMIT` (como
`write_album_import`). La reserva, el presupuesto del proveedor y la lectura son
de quien llama (S5b2).

Dos reglas mandan sobre todo lo demás:

- **Cerco [R10]:** lo primero es leer la fila de `album_provider_ref` con
  `FOR UPDATE` y comprobar que `refresh_claimed_until` sigue siendo el valor que
  este trabajador reservó. Si no, otro trabajador la tomó (o la reserva expiró y
  se renovó): no se escribe nada.
- **Unión obligatoria [A7]:** todo `UPDATE` de `album` o `album_track` usa el
  `album_id` leído de esa fila. Un álbum que no es una copia no se toca nunca.

Nunca se borra: la aplicación no tiene `DELETE`. Una pista existente no se
reescribe (§1.3); sólo se le rellena la carátula si no tenía.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit import store as audit_store
from melora.audit.entry import (
    AlbumBrowseId,
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    RefreshSkipReason,
)
from melora.catalog.album_import import PROVIDER, _track_for_position
from melora.catalog.album_refresh_plan import (
    ExistingEntry,
    NewEntry,
    RefreshDecision,
    RefreshOutcome,
)
from melora.catalog.artist_identity import resolve_artist_for_insert
from melora.catalog.normalization import NORMALIZER_VERSION

_DISC_NO = 1
#: Aparta las posiciones actuales para que renumerar no choque con
#: UNIQUE (album_id, disc_no, track_no) a mitad de la pasada.
_SHIFT = 10000

_LOCK_REF_SQL = text(
    "SELECT album_id, refresh_claimed_until FROM album_provider_ref "
    "WHERE provider = :provider AND external_id = :external_id FOR UPDATE"
)
_UPDATE_METADATA_SQL = text(
    "UPDATE album SET title = :title, title_normalized = :title_normalized, "
    "release_year = :release_year, primary_artist_id = :primary_artist_id "
    "WHERE id = :album_id"
)
_UPDATE_ARTWORK_SQL = text("UPDATE album SET artwork_id = :artwork_id WHERE id = :album_id")
_SHIFT_POSITIONS_SQL = text(
    "UPDATE album_track SET track_no = track_no + :shift WHERE album_id = :album_id"
)
_RENUMBER_SQL = text(
    "UPDATE album_track SET track_no = :track_no, "
    "upstream_missing_since = CASE WHEN :is_missing "
    "THEN COALESCE(upstream_missing_since, :now) ELSE NULL END "
    "WHERE album_id = :album_id AND track_id = :track_id"
)
_INSERT_ALBUM_TRACK_SQL = text(
    "INSERT INTO album_track (album_id, track_id, disc_no, track_no, provider_video_id) "
    "VALUES (:album_id, :track_id, :disc_no, :track_no, :provider_video_id)"
)
_ALBUM_TRACK_IDS_SQL = text("SELECT track_id FROM album_track WHERE album_id = :album_id")
_UPDATE_TOTAL_TRACKS_SQL = text("UPDATE album SET total_tracks = :total_tracks WHERE id = :album_id")
# Las filas que el plan no conoce (sin `provider_video_id`) siguen desplazadas: van al final,
# en su orden, para que no se queden en `track_no + 10000` ni crezcan en cada refresco.
_PLACE_LEFTOVERS_SQL = text(
    "UPDATE album_track AS at SET track_no = :after + ranked.n "
    "FROM (SELECT track_id, row_number() OVER (ORDER BY track_no) AS n "
    "      FROM album_track WHERE album_id = :album_id AND track_no >= :shift) AS ranked "
    "WHERE at.album_id = :album_id AND at.track_id = ranked.track_id"
)
_RELEASE_REF_SQL = text(
    "UPDATE album_provider_ref SET fetched_at = :now, refresh_claimed_until = NULL, "
    "upstream_suspect_since = CASE WHEN :clear_suspect_since THEN NULL ELSE upstream_suspect_since END "
    "WHERE provider = :provider AND external_id = :external_id"
)
_WAIT_REF_SQL = text(
    "UPDATE album_provider_ref SET refresh_claimed_until = :until, "
    "upstream_suspect_since = CASE WHEN :set_suspect_since THEN :now ELSE upstream_suspect_since END "
    "WHERE provider = :provider AND external_id = :external_id"
)

_SKIP_REASONS = {
    RefreshOutcome.SKIP_CAP: RefreshSkipReason.POSITION_CAP,
    RefreshOutcome.SKIP_NOT_IMPORTABLE: RefreshSkipReason.NOT_IMPORTABLE,
}


class ApplyStatus(Enum):
    APPLIED = "applied"
    #: La reserva ya no es nuestra: no se escribió nada.
    NOT_MINE = "not_mine"


@dataclass(frozen=True, slots=True)
class ApplyResult:
    status: ApplyStatus
    #: Posiciones nuevas cuya pista ya estaba en el álbum: se omiten (PK `(album_id, track_id)`).
    duplicates_skipped: int = 0
    tracks_created: int = 0
    tracks_reused: int = 0


async def apply_refresh(
    connection: AsyncConnection,
    *,
    browse_id: str,
    mine: datetime,
    decision: RefreshDecision,
    artwork_id: uuid.UUID | None,
    now: datetime,
) -> ApplyResult:
    """Aplica `decision` a la copia de `browse_id` si `mine` sigue siendo su reserva."""
    ref = (
        await connection.execute(_LOCK_REF_SQL, {"provider": PROVIDER, "external_id": browse_id})
    ).one_or_none()
    if ref is None or ref.refresh_claimed_until != mine:
        return ApplyResult(ApplyStatus.NOT_MINE)
    album_id: uuid.UUID = ref.album_id

    outcome = decision.outcome
    if outcome is RefreshOutcome.APPLY:
        return await _apply_merge(
            connection, browse_id, album_id, decision, artwork_id=artwork_id, now=now
        )

    if outcome is RefreshOutcome.METADATA_ONLY:
        await _write_metadata_and_artwork(connection, album_id, decision, artwork_id)
    elif outcome in _SKIP_REASONS:
        await _record_skipped(connection, album_id, browse_id, _SKIP_REASONS[outcome])

    await _wait(connection, browse_id, decision, now)
    return ApplyResult(ApplyStatus.APPLIED)


async def _apply_merge(
    connection: AsyncConnection,
    browse_id: str,
    album_id: uuid.UUID,
    decision: RefreshDecision,
    *,
    artwork_id: uuid.UUID | None,
    now: datetime,
) -> ApplyResult:
    await _write_metadata_and_artwork(connection, album_id, decision, artwork_id)
    await connection.execute(_SHIFT_POSITIONS_SQL, {"album_id": album_id, "shift": _SHIFT})

    # Una posición nueva puede resolver a una pista que ya está en el álbum, incluso a una
    # que una entrada existente más adelante va a renumerar o a una fila sin `provider_video_id`
    # que el plan no conoce: se siembra con todas las del álbum, leídas tras el `FOR UPDATE`.
    track_ids_in_album = set(
        (await connection.execute(_ALBUM_TRACK_IDS_SQL, {"album_id": album_id})).scalars().all()
    )
    written = created = reused = duplicates = 0
    for entry in decision.entries:
        if isinstance(entry, ExistingEntry):
            await connection.execute(
                _RENUMBER_SQL,
                {
                    "album_id": album_id,
                    "track_id": entry.track_id,
                    "track_no": entry.track_no,
                    "is_missing": entry.is_missing,
                    "now": now,
                },
            )
            written += 1
            continue
        assert isinstance(entry, NewEntry)
        track_id, was_created = await _track_for_position(connection, entry.position, artwork_id)
        if track_id in track_ids_in_album:
            duplicates += 1
            continue
        track_ids_in_album.add(track_id)
        created += was_created
        reused += not was_created
        await connection.execute(
            _INSERT_ALBUM_TRACK_SQL,
            {
                "album_id": album_id,
                "track_id": track_id,
                "disc_no": _DISC_NO,
                "track_no": entry.track_no,
                "provider_video_id": entry.position.video_id,
            },
        )
        written += 1

    last_track_no = max((entry.track_no for entry in decision.entries), default=0)
    leftovers = await connection.execute(
        _PLACE_LEFTOVERS_SQL, {"after": last_track_no, "album_id": album_id, "shift": _SHIFT}
    )
    written += leftovers.rowcount
    await connection.execute(
        _UPDATE_TOTAL_TRACKS_SQL, {"total_tracks": written, "album_id": album_id}
    )
    await connection.execute(
        _RELEASE_REF_SQL,
        {
            "provider": PROVIDER,
            "external_id": browse_id,
            "now": now,
            "clear_suspect_since": decision.clear_suspect_since,
        },
    )
    summary = decision.summary
    await _record(
        connection,
        AuditAction.CATALOG_ALBUM_IMPORT_REFRESHED,
        album_id,
        ChangeSummary.album_import_refreshed(
            AlbumBrowseId(browse_id),
            added=summary.added,
            marked=summary.marked,
            unmarked=summary.unmarked,
            kept=summary.kept,
            duplicates_skipped=duplicates,
        ),
    )
    return ApplyResult(
        ApplyStatus.APPLIED,
        duplicates_skipped=duplicates,
        tracks_created=created,
        tracks_reused=reused,
    )


async def _write_metadata_and_artwork(
    connection: AsyncConnection,
    album_id: uuid.UUID,
    decision: RefreshDecision,
    artwork_id: uuid.UUID | None,
) -> None:
    metadata = decision.metadata
    if metadata is not None:
        artist = metadata.album_artist
        artist_id = await resolve_artist_for_insert(
            connection,
            youtube_music_id=artist.youtube_music_id,
            artist_name=artist.name,
            artist_name_normalized=artist.name_normalized,
            normalizer_version=NORMALIZER_VERSION,
        )
        await connection.execute(
            _UPDATE_METADATA_SQL,
            {
                "album_id": album_id,
                "title": metadata.title,
                "title_normalized": metadata.title_normalized,
                "release_year": metadata.release_year,
                "primary_artist_id": artist_id,
            },
        )
    if artwork_id is not None:
        await connection.execute(
            _UPDATE_ARTWORK_SQL, {"album_id": album_id, "artwork_id": artwork_id}
        )


async def _wait(
    connection: AsyncConnection, browse_id: str, decision: RefreshDecision, now: datetime
) -> None:
    wait: timedelta | None = decision.wait
    if wait is None:
        raise ValueError(f"La decisión {decision.outcome.value} necesita una espera.")
    await connection.execute(
        _WAIT_REF_SQL,
        {
            "provider": PROVIDER,
            "external_id": browse_id,
            "until": now + wait,
            "now": now,
            "set_suspect_since": decision.set_suspect_since,
        },
    )


async def _record_skipped(
    connection: AsyncConnection, album_id: uuid.UUID, browse_id: str, reason: RefreshSkipReason
) -> None:
    await _record(
        connection,
        AuditAction.CATALOG_ALBUM_IMPORT_REFRESH_SKIPPED,
        album_id,
        ChangeSummary.album_import_refresh_skipped(AlbumBrowseId(browse_id), reason),
    )


async def _record(
    connection: AsyncConnection,
    action: AuditAction,
    album_id: uuid.UUID,
    change_summary: ChangeSummary,
) -> None:
    await audit_store.record(
        connection,
        AuditEntry(
            action=action,
            outcome=AuditOutcome.SUCCEEDED,
            actor=AuditActor.system(),
            resource=AuditResource(AuditResourceType.ALBUM, album_id),
            change_summary=change_summary,
        ),
    )
