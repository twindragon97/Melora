"""Conversión única de los álbumes externos guardados a copias del catálogo (D-257.7, §6).

Paso de arranque, idempotente: cada fila de `saved_external_album` pasa a ser una copia
(`album` + `album_provider_ref`) guardada en `saved_album` con su `saved_at` original, y
la fila vieja se borra **en la misma transacción**. Una fila convertida ya no existe y una
copia existente se reutiliza, así que repetir el arranque no hace nada.

Ni la lectura del proveedor ni el registro de carátulas van dentro de una transacción.
Lo que no se pudo hacer (proveedor caído, presupuesto agotado, importación rechazada) deja
la fila intacta para el siguiente arranque. Cada fila es independiente: un fallo se
registra por **tipo** y no frena a las demás. Sin tope diario y sin contar para él: la
auditoría lleva actor `system`, y el tope cuenta por `actor_user_id`.

El proveedor, las carátulas y el presupuesto llegan como protocolos: `library/` no importa
de `interfaces/`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit import store as audit_store
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AlbumBrowseId,
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    AuditTargetUser,
    ChangeSummary,
)
from melora.catalog.album_import import (
    AlbumImportRejected,
    AlbumImportResult,
    plan_album_import,
    write_album_import,
    write_minimal_album_copy,
)
from melora.library.external_album_save import find_imported_album
from melora.library.followed_external_artist_store import EXTERNAL_PROVIDER
from melora.library.saved_album_store import put_saved_album_at
from melora.library.saved_external_album_store import delete_external_save
from melora.providers.catalog import AlbumDetail, ImageRef

logger = logging.getLogger(__name__)

_COVER_KIND = "cover"
_STATUS_OK = "ok"
_STATUS_NOT_FOUND = "not_found"

# Más antiguo primero y `id` como desempate: orden estable entre arranques.
_SELECT_LEGACY_ROWS_SQL = text(
    "SELECT id, user_id, browse_id, title, artist_name, artwork_id, saved_at "
    "FROM saved_external_album WHERE provider = :provider ORDER BY saved_at, id"
)
# El `IS NULL` va en el SQL: una carátula que el álbum ya tiene no se pisa.
_FILL_ALBUM_ARTWORK_SQL = text(
    "UPDATE album SET artwork_id = :artwork_id WHERE id = :album_id AND artwork_id IS NULL"
)

#: Lecturas al proveedor por hora de la conversión de arranque. Es un trabajo único y finito, por
#: eso es una constante y no un ajuste; el refresco tiene su propio presupuesto.
CONVERSION_READS_PER_HOUR = 30


@dataclass(frozen=True, slots=True)
class LegacyAlbumSave:
    user_id: uuid.UUID
    browse_id: str
    title: str
    artist_name: str | None
    artwork_id: uuid.UUID | None
    saved_at: datetime


class FetchedAlbumLike(Protocol):
    @property
    def status(self) -> str: ...
    @property
    def album(self) -> AlbumDetail | None: ...
    @property
    def audio_versions_resolved(self) -> bool: ...


class AlbumReader(Protocol):
    async def fetch_album_for_refresh(self, *, browse_id: str) -> FetchedAlbumLike: ...


class CoverRegistrar(Protocol):
    async def register_source(self, images: Sequence[ImageRef], kind: str) -> uuid.UUID | None: ...


class AttemptBudget(Protocol):
    def try_acquire(self) -> bool: ...


class RowOutcome(Enum):
    CONVERTED = "converted"
    #: Se deja para el siguiente arranque; no se escribió ni se borró nada.
    SKIPPED = "skipped"
    BUDGET_EXHAUSTED = "budget_exhausted"


@dataclass(frozen=True, slots=True)
class ConversionReport:
    converted: int = 0
    skipped: int = 0
    failed: int = 0
    budget_exhausted: bool = False


class SavedAlbumConversion:
    def __init__(
        self,
        engine: AsyncEngine,
        reader: AlbumReader,
        covers: CoverRegistrar,
        budget: AttemptBudget,
    ) -> None:
        self._engine = engine
        self._reader = reader
        self._covers = covers
        self._budget = budget

    async def run_once(self) -> ConversionReport:
        async with self._engine.connect() as connection:
            rows = [
                LegacyAlbumSave(
                    user_id=row.user_id,
                    browse_id=row.browse_id,
                    title=row.title,
                    artist_name=row.artist_name,
                    artwork_id=row.artwork_id,
                    saved_at=row.saved_at,
                )
                for row in await connection.execute(
                    _SELECT_LEGACY_ROWS_SQL, {"provider": EXTERNAL_PROVIDER}
                )
            ]
        converted = skipped = failed = 0
        for row in rows:
            try:
                outcome = await self._convert(row)
            except Exception as error:  # noqa: BLE001 - una fila no frena a las demás
                failed += 1
                logger.error("saved album conversion failed for a row: %s", type(error).__name__)
                continue
            if outcome is RowOutcome.BUDGET_EXHAUSTED:
                return ConversionReport(converted, skipped, failed, budget_exhausted=True)
            if outcome is RowOutcome.CONVERTED:
                converted += 1
            else:
                skipped += 1
        return ConversionReport(converted, skipped, failed)

    async def _convert(self, row: LegacyAlbumSave) -> RowOutcome:
        async with self._engine.connect() as connection:
            existing_album_id = await find_imported_album(connection, row.browse_id)
        if existing_album_id is not None:
            async with self._engine.begin() as connection:
                await _save_and_drop_legacy(connection, row, existing_album_id)
            return RowOutcome.CONVERTED

        if not self._budget.try_acquire():
            return RowOutcome.BUDGET_EXHAUSTED
        fetched = await self._reader.fetch_album_for_refresh(browse_id=row.browse_id)

        if fetched.status == _STATUS_OK and fetched.album is not None:
            try:
                plan = plan_album_import(
                    fetched.album, audio_versions_resolved=fetched.audio_versions_resolved
                )
            except AlbumImportRejected as rejection:
                logger.warning(
                    "saved album conversion skipped a row: %s", type(rejection).__name__
                )
                return RowOutcome.SKIPPED
            cover_id = (
                await self._covers.register_source(fetched.album.images, _COVER_KIND)
                if fetched.album.images
                else None
            )
            async with self._engine.begin() as connection:
                imported = await write_album_import(connection, plan, artwork_id=cover_id)
                await _finish(connection, row, imported)
            return RowOutcome.CONVERTED

        if fetched.status == _STATUS_NOT_FOUND:
            async with self._engine.begin() as connection:
                try:
                    imported = await write_minimal_album_copy(
                        connection,
                        browse_id=row.browse_id,
                        title=row.title,
                        artist_name=row.artist_name,
                        artwork_id=row.artwork_id,
                    )
                except AlbumImportRejected as rejection:
                    logger.warning(
                        "saved album conversion skipped a row: %s", type(rejection).__name__
                    )
                    return RowOutcome.SKIPPED
                await _finish(connection, row, imported)
            return RowOutcome.CONVERTED

        # UNAVAILABLE o limitado: nada se escribe ni se borra.
        return RowOutcome.SKIPPED


async def _finish(
    connection: AsyncConnection, row: LegacyAlbumSave, imported: AlbumImportResult
) -> None:
    if imported.created:
        await _record_created(connection, row, imported)
    await _save_and_drop_legacy(connection, row, imported.album_id)


async def _save_and_drop_legacy(
    connection: AsyncConnection, row: LegacyAlbumSave, album_id: uuid.UUID
) -> None:
    if row.artwork_id is not None:
        await connection.execute(
            _FILL_ALBUM_ARTWORK_SQL, {"artwork_id": row.artwork_id, "album_id": album_id}
        )
    await put_saved_album_at(connection, row.user_id, album_id, row.saved_at)
    await delete_external_save(connection, row.user_id, row.browse_id)


async def _record_created(
    connection: AsyncConnection, row: LegacyAlbumSave, imported: AlbumImportResult
) -> None:
    owner = await load_audit_actor(connection, user_id=row.user_id, session_id=None)
    assert owner.user_id is not None and owner.display_name is not None and owner.role is not None
    await audit_store.record(
        connection,
        AuditEntry(
            action=AuditAction.CATALOG_ALBUM_IMPORT_CREATED,
            outcome=AuditOutcome.SUCCEEDED,
            actor=AuditActor.system(),
            target_user=AuditTargetUser(
                user_id=owner.user_id, display_name=owner.display_name, role=owner.role
            ),
            resource=AuditResource(AuditResourceType.ALBUM, imported.album_id),
            change_summary=ChangeSummary.album_import_created(
                AlbumBrowseId(row.browse_id), imported.tracks_created, imported.tracks_reused
            ),
        ),
    )
