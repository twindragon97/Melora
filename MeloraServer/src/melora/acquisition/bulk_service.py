"""«Download all»: crear o unirse a un lote, y cancelarlo (m14 §3.1 y §3.3).

Es un servicio aparte y no métodos de `AcquisitionService` porque este último
es el pipeline de admisión de **una** pista (E1-E3) y ya pesa casi 800 líneas;
el lote lo **compone** (llama a `ensure_playable_on`, el núcleo que M13 dejó
reutilizable sobre una conexión ajena) y añade la lista, el snapshot y los
items. Sin herencia: recibe el servicio de adquisición.

Alcance de esta pieza (S3): fuentes internas `playlist`, `album` y `liked`.
El álbum externo, la previsualización y el aviso D-219 son de S3b.

El permiso `downloads.request` **no** se comprueba aquí: la ruta lo exige con
`requires_permission(Permission.DOWNLOADS_REQUEST)` (S6), igual que
`routes/downloads.py`; repetirlo en el servicio sería una segunda fuente de
verdad para la misma regla.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store, store
from melora.acquisition.bulk_store import BulkSnapshot, NewBulkItem
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
    RequesterOrigin,
)
from melora.acquisition.service import (
    AcquisitionService,
    ActiveRequestQuotaExceededError,
    EnsureOutcome,
    OnFailedPolicy,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
    VariantKeyMismatchError,
    close_job_if_no_requesters,
)
from melora.catalog.queries import CatalogStore, UnknownAlbumError
from melora.library import like_store, playlist_store
from melora.matching import store as matching_store
from melora.platform.errors import DatabaseUnavailableError, MeloraError

#: `source_ref` de la lista Liked, que es una por usuario (m14 §2).
LIKED_SOURCE_REF = "liked"


class BulkListNotFoundError(MeloraError):
    """La lista no existe, no es visible para el usuario o el `source_ref` no es
    válido para ese tipo. Intención HTTP: `404`. Las tres causas colapsan: no se
    distingue «no existe» de «es de otro».
    """


class BulkNotFoundError(MeloraError):
    """El lote no existe o es de otro usuario. Intención HTTP: `404`."""


class UnsupportedBulkSourceError(MeloraError):
    """`source_kind` que esta pieza no admite (los demás llegan en S3b o después).
    Intención HTTP: `422`.
    """


class CreateBulkOutcome(StrEnum):
    CREATED = "created"
    JOINED = "joined"
    NOTHING_MISSING = "nothing_missing"


@dataclass(frozen=True, slots=True)
class BulkCounts:
    """Reparto de la foto. `total` incluye las pistas ya disponibles, que no
    tienen item; el resto cuenta items por estado.
    """

    total: int
    available: int
    deferred: int
    active: int
    needs_pick: int
    failed: int


@dataclass(frozen=True, slots=True)
class CreateBulkResult:
    outcome: CreateBulkOutcome
    #: `None` solo en `NOTHING_MISSING`: no se crea lote.
    bulk: BulkSnapshot | None
    counts: BulkCounts


@dataclass(frozen=True, slots=True)
class _SnapshotEntry:
    track_id: uuid.UUID
    #: `None` si hay que consultarlo (playlist, Liked); el álbum ya lo trae.
    variant_key: str | None


_LIVE_ITEM_STATES = frozenset(
    {BulkItemState.DEFERRED, BulkItemState.ACTIVE, BulkItemState.NEEDS_PICK}
)
_SUPPORTED_KINDS = frozenset(
    {BulkSourceKind.PLAYLIST, BulkSourceKind.ALBUM, BulkSourceKind.LIKED}
)


def _count(total: int, items: Sequence[NewBulkItem | bulk_store.BulkItemSnapshot]) -> BulkCounts:
    def of(state: BulkItemState) -> int:
        return sum(1 for item in items if item.state is state)

    return BulkCounts(
        total=total,
        available=total - len(items),
        deferred=of(BulkItemState.DEFERRED),
        active=of(BulkItemState.ACTIVE),
        needs_pick=of(BulkItemState.NEEDS_PICK),
        failed=of(BulkItemState.FAILED),
    )


class BulkDownloadService:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        acquisition: AcquisitionService,
        catalog: CatalogStore,
    ) -> None:
        self._engine = engine
        self._acquisition = acquisition
        self._catalog = catalog

    async def create_bulk(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        source_kind: BulkSourceKind,
        source_ref: str,
    ) -> CreateBulkResult:
        """Crea el lote de una lista, se une al que ya está en curso, o dice que
        no falta nada (m14 §3.1, pasos 1-5).

        Lanza `UnsupportedBulkSourceError`, `BulkListNotFoundError` y
        `DatabaseUnavailableError`.

        `NOTHING_MISSING` **confirma** la transacción en vez de deshacerla: en
        ese camino no se escribió nada salvo, quizá, el asentado de un lote
        anterior ya terminado, que conviene conservar.
        """
        if source_kind not in _SUPPORTED_KINDS:
            raise UnsupportedBulkSourceError(f"Tipo de lista no admitido: {source_kind.value}.")
        normalized_ref = _normalize_ref(source_kind, source_ref)

        # Fuera de la transacción: el catálogo abre su propia conexión.
        album_entries = (
            await self._load_album(uuid.UUID(normalized_ref))
            if source_kind is BulkSourceKind.ALBUM
            else None
        )
        try:
            async with self._engine.begin() as connection:
                await store.lock_active_request_quota(connection, user_id=user_id)
                entries = (
                    album_entries
                    if album_entries is not None
                    else await self._load_own_list(connection, user_id, source_kind, normalized_ref)
                )
                return await self._create_or_join(
                    connection,
                    user_id=user_id,
                    session_id=session_id,
                    source_kind=source_kind,
                    source_ref=normalized_ref,
                    entries=entries,
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo crear la descarga masiva.") from exc

    async def cancel_bulk(self, *, user_id: uuid.UUID, bulk_id: uuid.UUID) -> BulkSnapshot:
        """Cancela el lote (m14 §3.3) y devuelve su estado final. Idempotente:
        uno ya `finished` o `cancelled` se devuelve igual, sin tocar nada.

        Lanza `BulkNotFoundError` si no existe o es de otro, y
        `DatabaseUnavailableError`.
        """
        try:
            async with self._engine.begin() as connection:
                await store.lock_active_request_quota(connection, user_id=user_id)
                bulk = await bulk_store.read_bulk(connection, user_id=user_id, bulk_id=bulk_id)
                if bulk is None:
                    raise BulkNotFoundError(f"No existe el lote {bulk_id}.")
                if bulk.state is not BulkState.ACTIVE:
                    return bulk

                job_ids = await bulk_store.cancel_bulk_items(
                    connection, user_id=user_id, bulk_id=bulk_id
                )
                await self._release_jobs(connection, user_id=user_id, job_ids=job_ids)
                await bulk_store.mark_bulk_cancelled(connection, user_id=user_id, bulk_id=bulk_id)
                cancelled = await bulk_store.read_bulk(
                    connection, user_id=user_id, bulk_id=bulk_id
                )
                if cancelled is None:
                    raise DatabaseUnavailableError("El lote desapareció durante su cancelación.")
                return cancelled
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo cancelar la descarga masiva.") from exc

    async def _release_jobs(
        self, connection: AsyncConnection, *, user_id: uuid.UUID, job_ids: list[uuid.UUID]
    ) -> None:
        """Retira la solicitud del usuario de cada job que el lote tenía, salvo
        que otro item vivo suyo siga esperándolo o la solicitud no la hiciera el
        lote (`origin`). Se llama **después** de cancelar los items del lote, para
        que `user_has_other_live_item_on_job` no cuente los del propio lote.
        Los jobs se bloquean en orden de id para no cruzarse con otro lote.
        """
        for job_id in sorted(set(job_ids)):
            if await bulk_store.user_has_other_live_item_on_job(
                connection, user_id=user_id, job_id=job_id
            ):
                continue
            locked_job = await store.lock_job(connection, job_id=job_id)
            if locked_job is None:
                continue
            withdrew = await store.mark_requester_cancelled(
                connection,
                job_id=job_id,
                user_id=user_id,
                only_origin=RequesterOrigin.DOWNLOAD_ALL,
            )
            if withdrew:
                await close_job_if_no_requesters(connection, locked_job)

    async def _create_or_join(
        self,
        connection: AsyncConnection,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        source_kind: BulkSourceKind,
        source_ref: str,
        entries: list[_SnapshotEntry],
    ) -> CreateBulkResult:
        existing = await bulk_store.find_active_bulk(
            connection, user_id=user_id, source_kind=source_kind, source_ref=source_ref
        )
        if existing is not None:
            if await bulk_store.bulk_is_in_progress(connection, bulk_id=existing.id):
                items = await bulk_store.list_bulk_items(
                    connection, user_id=user_id, bulk_id=existing.id
                )
                return CreateBulkResult(
                    CreateBulkOutcome.JOINED, existing, _count(existing.item_count, items)
                )
            # Asentarlo aquí cierra la carrera con el drenador sin una segunda
            # fuente de verdad (§3.1 paso 2).
            await bulk_store.mark_bulk_finished(connection, bulk_id=existing.id)

        items = await self._admit_entries(connection, user_id=user_id, entries=entries)
        counts = _count(len(entries), items)
        if not any(item.state in _LIVE_ITEM_STATES for item in items):
            return CreateBulkResult(CreateBulkOutcome.NOTHING_MISSING, None, counts)

        bulk_id = await bulk_store.insert_bulk(
            connection,
            user_id=user_id,
            source_kind=source_kind,
            source_ref=source_ref,
            created_session_id=session_id,
            item_count=len(entries),
        )
        if bulk_id is None:
            # Con la clave 5 tomada y el lote anterior asentado no hay otro
            # activo posible: es un estado imposible, no un «unirse».
            raise DatabaseUnavailableError("Ya había un lote activo tras asentar el anterior.")
        await bulk_store.insert_items(connection, bulk_id=bulk_id, items=items)
        created = await bulk_store.read_bulk(connection, user_id=user_id, bulk_id=bulk_id)
        if created is None:
            raise DatabaseUnavailableError("El lote recién creado no se puede leer.")
        return CreateBulkResult(CreateBulkOutcome.CREATED, created, counts)

    async def _admit_entries(
        self, connection: AsyncConnection, *, user_id: uuid.UUID, entries: list[_SnapshotEntry]
    ) -> list[NewBulkItem]:
        """Una decisión por pista (§3.1 paso 4). Las ya disponibles no dan item."""
        items: list[NewBulkItem] = []
        for position, entry in enumerate(entries):
            variant_key = entry.variant_key
            if variant_key is None:
                variant_key = await store.track_variant_key(connection, entry.track_id)
                if variant_key is None:
                    continue
            item = await self._admit_track(
                connection,
                user_id=user_id,
                position=position,
                track_id=entry.track_id,
                variant_key=variant_key,
            )
            if item is not None:
                items.append(item)
        return items

    async def _admit_track(
        self,
        connection: AsyncConnection,
        *,
        user_id: uuid.UUID,
        position: int,
        track_id: uuid.UUID,
        variant_key: str,
    ) -> NewBulkItem | None:
        def item(
            state: BulkItemState,
            *,
            deferred_reason: BulkDeferredReason | None = None,
            job_id: uuid.UUID | None = None,
            resolution_id: uuid.UUID | None = None,
        ) -> NewBulkItem:
            return NewBulkItem(
                position=position,
                track_id=track_id,
                variant_key=variant_key,
                external_video_id=None,
                display_snapshot={},
                state=state,
                deferred_reason=deferred_reason,
                job_id=job_id,
                resolution_id=resolution_id,
            )

        try:
            ensured = await self._acquisition.ensure_playable_on(
                connection,
                track_id=track_id,
                variant_key=variant_key,
                user_id=user_id,
                origin=RequesterOrigin.DOWNLOAD_ALL,
                on_failed=OnFailedPolicy.SKIP,
            )
        except ActiveRequestQuotaExceededError:
            return item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)
        except TrackIdentityNotConfirmedError:
            resolution_id = await matching_store.find_pending_for_track(
                connection, track_id=track_id, requested_by_user_id=user_id
            )
            if resolution_id is not None:
                return item(BulkItemState.NEEDS_PICK, resolution_id=resolution_id)
            return item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY)
        except (TrackNotFoundError, VariantKeyMismatchError):
            return None

        if ensured.outcome is EnsureOutcome.ALREADY_IN_POOL:
            return None
        if ensured.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED:
            return NewBulkItem(
                position=position,
                track_id=track_id,
                variant_key=variant_key,
                external_video_id=None,
                display_snapshot={},
                state=BulkItemState.FAILED,
                failure_class=BulkFailureClass.PREVIOUS_FAILURE,
                job_id=ensured.job_id,
            )
        return item(BulkItemState.ACTIVE, job_id=ensured.job_id)

    async def _load_album(self, album_id: uuid.UUID) -> list[_SnapshotEntry]:
        try:
            detail = await self._catalog.get_album_with_tracks(album_id)
        except UnknownAlbumError as exc:
            raise BulkListNotFoundError(f"No existe el álbum {album_id}.") from exc
        return _dedupe(
            _SnapshotEntry(track.id, track.variant_key) for track in detail.tracks
        )

    async def _load_own_list(
        self,
        connection: AsyncConnection,
        user_id: uuid.UUID,
        source_kind: BulkSourceKind,
        source_ref: str,
    ) -> list[_SnapshotEntry]:
        if source_kind is BulkSourceKind.LIKED:
            liked_count = await like_store.count_liked_tracks(connection, user_id)
            liked = await like_store.list_liked_tracks(
                connection, user_id, cursor=None, limit=liked_count
            )
            return _dedupe(_SnapshotEntry(row.track_id, None) for row in liked)

        playlist = await playlist_store.get_playlist(connection, user_id, uuid.UUID(source_ref))
        if playlist is None:
            raise BulkListNotFoundError(f"No existe la playlist {source_ref}.")
        ordered = sorted(playlist.items, key=lambda record: record.position)
        return _dedupe(_SnapshotEntry(record.track_id, None) for record in ordered)


def _normalize_ref(source_kind: BulkSourceKind, source_ref: str) -> str:
    """`liked` lleva siempre `'liked'`; playlist y álbum, un UUID canónico."""
    if source_kind is BulkSourceKind.LIKED:
        return LIKED_SOURCE_REF
    try:
        return str(uuid.UUID(source_ref))
    except ValueError as exc:
        raise BulkListNotFoundError("Identificador de lista no válido.") from exc


def _dedupe(entries: Iterable[_SnapshotEntry]) -> list[_SnapshotEntry]:
    """Una playlist puede repetir pista; el lote la pide una vez (único
    `(bulk_id, track_id, variant_key)`). Se queda con la primera aparición.
    """
    seen: set[uuid.UUID] = set()
    unique: list[_SnapshotEntry] = []
    for entry in entries:
        if entry.track_id in seen:
            continue
        seen.add(entry.track_id)
        unique.append(entry)
    return unique
