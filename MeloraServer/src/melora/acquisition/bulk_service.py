"""«Download all»: crear o unirse a un lote, y cancelarlo (m14 §3.1 y §3.3).

Es un servicio aparte y no métodos de `AcquisitionService` porque este último
es el pipeline de admisión de **una** pista (E1-E3) y ya pesa casi 800 líneas;
el lote lo **compone** (llama a `ensure_playable_on`, el núcleo que M13 dejó
reutilizable sobre una conexión ajena) y añade la lista, el snapshot y los
items. Sin herencia: recibe el servicio de adquisición.

Fuentes: `playlist`, `album` y `liked` (S3) y `external_album` (S3b), con el
aviso D-219 y `preview_bulk`.

El álbum externo **no se pide aquí**: lo trae el proveedor y eso es de la capa
HTTP, que el dominio no puede importar. El llamador pasa la foto ya filtrada
(`ExternalBulkTrack`, en orden de álbum) y el servicio solo la cruza con el
catálogo.

El permiso `downloads.request` **no** se comprueba aquí: la ruta lo exige con
`requires_permission(Permission.DOWNLOADS_REQUEST)` (S6), igual que
`routes/downloads.py`; repetirlo en el servicio sería una segunda fuente de
verdad para la misma regla.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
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
from melora.acquisition.visible_tracks import find_visible_catalog_tracks
from melora.audit.search_result_audit import count_search_result_downloads
from melora.catalog.album_copy_read import load_album_copy
from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.catalog.queries import CatalogStore, UnknownAlbumError
from melora.data.advisory_lock import is_deadlock_detected
from melora.library import like_store, playlist_store
from melora.library.rules import MAX_ITEMS_PER_PLAYLIST
from melora.matching import store as matching_store
from melora.personalization.mix_reading import get_mix
from melora.platform.errors import DatabaseUnavailableError, MeloraError

#: Tope de pistas de una foto, para cualquier fuente: el de una playlist. Liked
#: no tiene tope propio, y sin este una lista enorme haría un lote enorme.
MAX_BULK_ITEMS = MAX_ITEMS_PER_PLAYLIST

#: Reintentos de `create_bulk` tras un interbloqueo (`40P01`) entre lotes de dos
#: usuarios, con una espera aleatoria para que no vuelvan a chocar a la vez.
DEADLOCK_RETRIES = 2
DEADLOCK_JITTER_SECONDS = (0.05, 0.2)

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


class BulkDeferralNotAcknowledgedError(MeloraError):
    """D-219: el álbum externo trae más pistas sin mapear de las que caben hoy
    en el tope diario y la llamada no trae `acknowledge_deferral`. No se escribió
    nada. Intención HTTP: `409 bulk.deferral_not_acknowledged`, con `fits_today`
    y `later` en la raíz del cuerpo.
    """

    def __init__(self, *, fits_today: int, later: int) -> None:
        super().__init__(
            f"{later} pistas quedarían para más tarde (caben hoy: {fits_today})."
        )
        self.fits_today = fits_today
        self.later = later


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
class ExternalBulkTrack:
    """Una pista del álbum externo, ya filtrada por `videoType` permitido por el
    llamador (S6) y en orden de álbum. `display_snapshot` es lo que el cliente
    pinta de una pista sin `track_id`.
    """

    video_id: str
    display_snapshot: dict[str, object]


@dataclass(frozen=True, slots=True)
class BulkPreview:
    """Respuesta de `preview_bulk` (m14 §3.2). `fits_today` y `later` solo para
    `external_album`; con `would_join` no hay aviso que dar (el `409` no ocurre
    al unirse), y es el cliente quien debe mirar `would_join` primero.
    """

    would_join: bool
    total: int
    missing: int
    external_missing: int
    fits_today: int | None
    later: int | None


@dataclass(frozen=True, slots=True)
class _SnapshotEntry:
    track_id: uuid.UUID
    #: `None` si hay que consultarlo (playlist, Liked); el álbum ya lo trae.
    variant_key: str | None


#: Una posición de la foto: una pista del catálogo, o una externa sin mapear.
_BulkEntry = _SnapshotEntry | ExternalBulkTrack


_LIVE_ITEM_STATES = frozenset(
    {BulkItemState.DEFERRED, BulkItemState.ACTIVE, BulkItemState.NEEDS_PICK}
)
_SUPPORTED_KINDS = frozenset(
    {
        BulkSourceKind.PLAYLIST,
        BulkSourceKind.ALBUM,
        BulkSourceKind.LIKED,
        BulkSourceKind.EXTERNAL_ALBUM,
        BulkSourceKind.MIX,
    }
)
EXTERNAL_ALBUM_REF_PREFIX = "ytmusic:"

# El `now()` de la base, porque las filas de auditoría se sellan con él: el tope
# tiene que medir con el mismo reloj que las escribe (como la materialización).
_DATABASE_NOW_SQL = text("SELECT now()")
# Debe ser la primera sentencia de la transacción.
_READ_ONLY_SQL = text("SET TRANSACTION READ ONLY")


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
        search_result_daily_cap: int,
        retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._engine = engine
        self._acquisition = acquisition
        self._catalog = catalog
        #: Tope diario de materializaciones de resultados externos
        #: (`load_search_result_daily_cap()`); lo inyecta quien construye el
        #: servicio para que el dominio no lea ajustes.
        self._search_result_daily_cap = search_result_daily_cap
        self._retry_sleep = retry_sleep

    async def create_bulk(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        source_kind: BulkSourceKind,
        source_ref: str,
        external_tracks: Sequence[ExternalBulkTrack] | None = None,
        copy_track_ids: Sequence[uuid.UUID] | None = None,
        acknowledge_deferral: bool = False,
    ) -> CreateBulkResult:
        """Crea el lote de una lista, se une al que ya está en curso, o dice que
        no falta nada (m14 §3.1, pasos 1-6).

        `external_tracks` es obligatorio para `external_album` y se rechaza para
        el resto, salvo que se pase `copy_track_ids` (la copia del catálogo, S4c),
        que lo sustituye. `acknowledge_deferral` solo importa en `external_album`.

        Lanza `UnsupportedBulkSourceError`, `BulkListNotFoundError`,
        `BulkDeferralNotAcknowledgedError` (D-219, sin escribir nada) y
        `DatabaseUnavailableError`.

        `NOTHING_MISSING` **confirma** la transacción en vez de deshacerla: en
        ese camino no se escribió nada salvo, quizá, el asentado de un lote
        anterior ya terminado, que conviene conservar.
        """
        normalized_ref = _validate_request(source_kind, source_ref, external_tracks, copy_track_ids)

        # Fuera de la transacción del lote: el álbum y la playlist abren la suya.
        preloaded = await self._load_preloaded_snapshot(user_id, source_kind, normalized_ref)
        for attempt in range(DEADLOCK_RETRIES + 1):
            try:
                async with self._engine.begin() as connection:
                    await store.lock_active_request_quota(connection, user_id=user_id)
                    entries = await self._collect_entries(
                        connection,
                        user_id=user_id,
                        source_kind=source_kind,
                        preloaded=preloaded,
                        external_tracks=external_tracks,
                        copy_track_ids=copy_track_ids,
                    )
                    return await self._create_or_join(
                        connection,
                        user_id=user_id,
                        session_id=session_id,
                        source_kind=source_kind,
                        source_ref=normalized_ref,
                        entries=entries,
                        acknowledge_deferral=acknowledge_deferral,
                    )
            except DBAPIError as exc:
                # La transacción se deshizo y la foto externa está en memoria:
                # repetirla entera es seguro.
                if is_deadlock_detected(exc) and attempt < DEADLOCK_RETRIES:
                    await self._retry_sleep(random.uniform(*DEADLOCK_JITTER_SECONDS))
                    continue
                raise DatabaseUnavailableError("No se pudo crear la descarga masiva.") from exc
            except SQLAlchemyError as exc:
                raise DatabaseUnavailableError("No se pudo crear la descarga masiva.") from exc
        raise AssertionError("unreachable")

    async def preview_bulk(
        self,
        *,
        user_id: uuid.UUID,
        source_kind: BulkSourceKind,
        source_ref: str,
        external_tracks: Sequence[ExternalBulkTrack] | None = None,
        copy_track_ids: Sequence[uuid.UUID] | None = None,
    ) -> BulkPreview:
        """Lo que haría `create_bulk`, sin escribir (m14 §3.2): transacción de
        solo lectura (`SET TRANSACTION READ ONLY`, la base lo impone), sin la
        clave 5 y sin llamar a `ensure_playable_on`.

        **Aproximación documentada:** `missing` son las pistas **no
        `AVAILABLE`** para la lista (disponibilidad compartida), más las
        externas sin mapear. No distingue lo que `create_bulk` dejaría como
        `failed(previous_failure)`, `needs_pick` o `deferred(identity)`: son
        pistas que faltan igualmente, y clasificarlas exige las consultas de
        trabajos y fallos previos por pista. Es una vista consultiva, sin la
        clave 5: otra petición puede cambiarla antes del `create`, y el `409`
        de D-219 del `create` es la verdad.

        Lanza `UnsupportedBulkSourceError`, `BulkListNotFoundError` y
        `DatabaseUnavailableError`.
        """
        normalized_ref = _validate_request(source_kind, source_ref, external_tracks, copy_track_ids)
        preloaded = await self._load_preloaded_snapshot(user_id, source_kind, normalized_ref)
        try:
            async with self._engine.begin() as connection:
                await connection.execute(_READ_ONLY_SQL)
                entries = await self._collect_entries(
                    connection,
                    user_id=user_id,
                    source_kind=source_kind,
                    preloaded=preloaded,
                    external_tracks=external_tracks,
                    copy_track_ids=copy_track_ids,
                )
                existing = await bulk_store.find_active_bulk(
                    connection,
                    user_id=user_id,
                    source_kind=source_kind,
                    source_ref=normalized_ref,
                )
                would_join = existing is not None and await bulk_store.bulk_is_in_progress(
                    connection, bulk_id=existing.id
                )
                track_ids = [e.track_id for e in entries if isinstance(e, _SnapshotEntry)]
                availability = await load_track_availability(connection, track_ids)
                external_missing = sum(1 for e in entries if isinstance(e, ExternalBulkTrack))
                missing = external_missing + sum(
                    1 for state in availability.values() if state is not TrackAvailability.AVAILABLE
                )
                fits_today: int | None = None
                later: int | None = None
                if source_kind is BulkSourceKind.EXTERNAL_ALBUM:
                    remaining = await self._remaining_today(connection, user_id)
                    fits_today = min(remaining, external_missing)
                    later = external_missing - fits_today
                return BulkPreview(
                    would_join=would_join,
                    total=len(entries),
                    missing=missing,
                    external_missing=external_missing,
                    fits_today=fits_today,
                    later=later,
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo previsualizar la descarga masiva.") from exc

    async def album_copy_track_ids(self, browse_id: str) -> list[uuid.UUID] | None:
        """Pistas de la copia de `browse_id` en orden de álbum, sin las marcadas
        sin audio (D-258); `None` si no hay copia o se convirtió sin lista de
        pistas (§6: entonces manda la página viva). No llama al proveedor (S4c).
        """
        try:
            async with self._engine.begin() as connection:
                copy = await load_album_copy(connection, browse_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la copia del álbum.") from exc
        if copy is None or copy.fetched_at is None:
            return None
        return [p.track_id for p in copy.positions if not p.is_missing_upstream]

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
        # Los jobs que siguen vivos para el usuario (otro lote, o una solicitud
        # suelta) cambian de lote que gobierna al cancelar éste.
        await store.recompute_effective_rank(connection, user_id=user_id, job_ids=job_ids)

    async def _create_or_join(
        self,
        connection: AsyncConnection,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        source_kind: BulkSourceKind,
        source_ref: str,
        entries: list[_BulkEntry],
        acknowledge_deferral: bool,
    ) -> CreateBulkResult:
        existing = await bulk_store.find_active_bulk(
            connection, user_id=user_id, source_kind=source_kind, source_ref=source_ref
        )
        if existing is not None and await bulk_store.bulk_is_in_progress(
            connection, bulk_id=existing.id
        ):
            items = await bulk_store.list_bulk_items(
                connection, user_id=user_id, bulk_id=existing.id
            )
            return CreateBulkResult(
                CreateBulkOutcome.JOINED, existing, _count(existing.item_count, items)
            )

        # D-219 (paso 6) va antes de la primera escritura, incluido el asentado
        # del lote terminado: un `409` no deja nada atrás.
        if source_kind is BulkSourceKind.EXTERNAL_ALBUM and not acknowledge_deferral:
            await self._ensure_deferral_acknowledged(connection, user_id, entries)

        if existing is not None:
            # Asentarlo aquí cierra la carrera con el drenador sin una segunda
            # fuente de verdad (§3.1 paso 2).
            await bulk_store.mark_bulk_finished(connection, bulk_id=existing.id)

        admission = await self._admit_entries(connection, user_id=user_id, entries=entries)
        items = admission.items
        # Las pistas borradas entre la foto y la admisión no cuentan como
        # disponibles: `item_count` y `total` salen de las que sobrevivieron.
        counts = _count(admission.survivors, items)
        if not any(item.state in _LIVE_ITEM_STATES for item in items):
            return CreateBulkResult(CreateBulkOutcome.NOTHING_MISSING, None, counts)

        bulk_id = await bulk_store.insert_bulk(
            connection,
            user_id=user_id,
            source_kind=source_kind,
            source_ref=source_ref,
            created_session_id=session_id,
            item_count=admission.survivors,
        )
        if bulk_id is None:
            # Con la clave 5 tomada y el lote anterior asentado no hay otro
            # activo posible: es un estado imposible, no un «unirse».
            raise DatabaseUnavailableError("Ya había un lote activo tras asentar el anterior.")
        await bulk_store.insert_items(connection, bulk_id=bulk_id, items=items)
        await store.recompute_effective_rank(
            connection,
            user_id=user_id,
            job_ids=[item.job_id for item in items if item.job_id is not None],
        )
        created = await bulk_store.read_bulk(connection, user_id=user_id, bulk_id=bulk_id)
        if created is None:
            raise DatabaseUnavailableError("El lote recién creado no se puede leer.")
        return CreateBulkResult(CreateBulkOutcome.CREATED, created, counts)

    async def _ensure_deferral_acknowledged(
        self, connection: AsyncConnection, user_id: uuid.UUID, entries: list[_BulkEntry]
    ) -> None:
        """D-219: las externas sin mapear que no caben hoy exigen el «sí» del
        usuario. Cuenta sobre la conexión del lote, ya con la clave 5 tomada.
        """
        unmapped = sum(1 for entry in entries if isinstance(entry, ExternalBulkTrack))
        if unmapped == 0:
            return
        remaining = await self._remaining_today(connection, user_id)
        if unmapped > remaining:
            raise BulkDeferralNotAcknowledgedError(
                fits_today=remaining, later=unmapped - remaining
            )

    async def _remaining_today(self, connection: AsyncConnection, user_id: uuid.UUID) -> int:
        now = await connection.scalar(_DATABASE_NOW_SQL)
        used = await count_search_result_downloads(connection, user_id, now)
        return max(0, self._search_result_daily_cap - used)

    async def _admit_entries(
        self, connection: AsyncConnection, *, user_id: uuid.UUID, entries: list[_BulkEntry]
    ) -> _Admission:
        """Una decisión por pista, **en el orden de la lista** (§3.1 paso 4, §3.6:
        con cuota, las primeras posiciones son las que se descargan). Las ya
        disponibles no dan item. Una externa sin mapear siempre queda
        `deferred(materialization)`: gastar el tope diario es cosa del drenador
        (S5), no de la creación.

        Dos usuarios con las mismas pistas en orden cruzado pueden interbloquearse
        en el índice único de jobs vivos; lo resuelve el reintento de
        `create_bulk`, no un orden de admisión distinto.
        """
        items: list[NewBulkItem] = []
        survivors = 0
        for position, entry in enumerate(entries):
            if isinstance(entry, ExternalBulkTrack):
                survivors += 1
                items.append(
                    NewBulkItem(
                        position=position,
                        track_id=None,
                        variant_key=None,
                        external_video_id=entry.video_id,
                        display_snapshot=entry.display_snapshot,
                        state=BulkItemState.DEFERRED,
                        deferred_reason=BulkDeferredReason.MATERIALIZATION,
                    )
                )
                continue
            variant_key = entry.variant_key
            if variant_key is None:
                variant_key = await store.track_variant_key(connection, entry.track_id)
                if variant_key is None:
                    continue
            admission = await _admit(
                self._acquisition,
                connection,
                user_id=user_id,
                position=position,
                track_id=entry.track_id,
                variant_key=variant_key,
            )
            if admission.vanished:
                continue
            survivors += 1
            if admission.item is not None:
                items.append(admission.item)
        return _Admission(items=items, survivors=survivors)

    async def _load_preloaded_snapshot(
        self, user_id: uuid.UUID, source_kind: BulkSourceKind, source_ref: str
    ) -> list[_BulkEntry] | None:
        """Las fuentes que se leen **fuera** de la transacción del lote: el álbum
        (el catálogo abre su conexión) y la playlist (transacción corta propia).
        """
        if source_kind is BulkSourceKind.ALBUM:
            return await self._load_album(uuid.UUID(source_ref))
        if source_kind is BulkSourceKind.PLAYLIST:
            return await self._load_playlist(user_id, uuid.UUID(source_ref))
        if source_kind is BulkSourceKind.MIX:
            return await self._load_mix(user_id, uuid.UUID(source_ref))
        return None

    async def _collect_entries(
        self,
        connection: AsyncConnection,
        *,
        user_id: uuid.UUID,
        source_kind: BulkSourceKind,
        preloaded: list[_BulkEntry] | None,
        external_tracks: Sequence[ExternalBulkTrack] | None,
        copy_track_ids: Sequence[uuid.UUID] | None,
    ) -> list[_BulkEntry]:
        """Foto de la lista en su orden visible (§3.1 paso 3), con el tope de
        `MAX_BULK_ITEMS` pistas para cualquier fuente.
        """
        if preloaded is not None:
            entries = preloaded
        elif copy_track_ids is not None:
            # Copia del catálogo (S4c): pistas del catálogo, sin `ExternalBulkTrack`.
            entries = _dedupe(_SnapshotEntry(track_id, None) for track_id in copy_track_ids)
        elif source_kind is BulkSourceKind.EXTERNAL_ALBUM:
            entries = await self._map_external_album(connection, user_id, external_tracks or [])
        else:
            entries = await self._load_liked(connection, user_id)
        return entries[:MAX_BULK_ITEMS]

    async def _map_external_album(
        self,
        connection: AsyncConnection,
        user_id: uuid.UUID,
        external_tracks: Sequence[ExternalBulkTrack],
    ) -> list[_BulkEntry]:
        """Cada `video_id` ya confirmado y visible para el usuario pasa a ser una
        pista del catálogo (no gasta tope); el resto queda como externa.
        """
        if not external_tracks:
            return []
        mapped = await find_visible_catalog_tracks(
            connection, user_id=user_id, video_ids=[track.video_id for track in external_tracks]
        )
        return _dedupe(
            _SnapshotEntry(mapped[track.video_id], None)
            if track.video_id in mapped
            else track
            for track in external_tracks
        )

    async def _load_album(self, album_id: uuid.UUID) -> list[_BulkEntry]:
        try:
            detail = await self._catalog.get_album_with_tracks(album_id)
        except UnknownAlbumError as exc:
            raise BulkListNotFoundError(f"No existe el álbum {album_id}.") from exc
        return _dedupe(
            _SnapshotEntry(track.id, track.variant_key) for track in detail.tracks
        )

    async def _load_liked(
        self, connection: AsyncConnection, user_id: uuid.UUID
    ) -> list[_BulkEntry]:
        # `list_liked_tracks` va del más reciente al más antiguo: por encima del
        # tope, la foto se queda con los más recientes.
        liked_count = await like_store.count_liked_tracks(connection, user_id)
        liked = await like_store.list_liked_tracks(
            connection, user_id, cursor=None, limit=min(liked_count, MAX_BULK_ITEMS)
        )
        return _dedupe(_SnapshotEntry(row.track_id, None) for row in liked)

    async def _load_playlist(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> list[_BulkEntry]:
        """Foto de la playlist en **su propia transacción corta**, antes de la del
        lote: así el lote no hereda el `lock_timeout` ni el `FOR SHARE` de
        `get_playlist`, y la lectura vale también para la previsualización.
        Propiedad y visibilidad las impone la propia lectura.
        """
        try:
            async with self._engine.begin() as connection:
                track_ids = await playlist_store.read_owned_track_ids(
                    connection, user_id, playlist_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la playlist.") from exc
        if track_ids is None:
            raise BulkListNotFoundError(f"No existe la playlist {playlist_id}.")
        return _dedupe(_SnapshotEntry(track_id, None) for track_id in track_ids)

    async def _load_mix(self, user_id: uuid.UUID, mix_id: uuid.UUID) -> list[_BulkEntry]:
        """Pistas de la generación vigente del mix, en su orden. La propiedad la impone la
        lectura (`mix.user_id`): uno ajeno y uno inexistente son el mismo `BulkListNotFoundError`.
        """
        try:
            async with self._engine.connect() as connection:
                found = await get_mix(connection, user_id, mix_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el mix.") from exc
        if found is None:
            raise BulkListNotFoundError(f"No existe el mix {mix_id}.")
        _, track_ids = found
        return _dedupe(_SnapshotEntry(track_id, None) for track_id in track_ids)


@dataclass(frozen=True, slots=True)
class _Admission:
    """Resultado de admitir una lista: los items y cuántas posiciones de la foto
    siguen existiendo (`survivors`, con las ya disponibles).
    """

    items: list[NewBulkItem]
    survivors: int


@dataclass(frozen=True, slots=True)
class _TrackAdmission:
    item: NewBulkItem | None
    #: La pista o su variante ya no existen: no cuenta en el lote.
    vanished: bool


async def admit_track(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    position: int,
    track_id: uuid.UUID,
    variant_key: str,
) -> NewBulkItem | None:
    """Una decisión de admisión de una pista (m14 §3.1 paso 4), con la clave 5
    del usuario ya tomada en `connection`. La comparten la creación del lote y
    el drenador (S5). `None` si no hay nada que esperar: ya está en la pool, o
    la pista o su variante ya no existen.
    """
    admission = await _admit(
        acquisition,
        connection,
        user_id=user_id,
        position=position,
        track_id=track_id,
        variant_key=variant_key,
    )
    return admission.item


async def _admit(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    position: int,
    track_id: uuid.UUID,
    variant_key: str,
) -> _TrackAdmission:
    def item(
        state: BulkItemState,
        *,
        deferred_reason: BulkDeferredReason | None = None,
        job_id: uuid.UUID | None = None,
        resolution_id: uuid.UUID | None = None,
    ) -> _TrackAdmission:
        return _TrackAdmission(
            NewBulkItem(
                position=position,
                track_id=track_id,
                variant_key=variant_key,
                external_video_id=None,
                display_snapshot={},
                state=state,
                deferred_reason=deferred_reason,
                job_id=job_id,
                resolution_id=resolution_id,
            ),
            vanished=False,
        )

    try:
        ensured = await acquisition.ensure_playable_on(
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
        return _TrackAdmission(None, vanished=True)

    if ensured.outcome is EnsureOutcome.ALREADY_IN_POOL:
        return _TrackAdmission(None, vanished=False)
    if ensured.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED:
        return _TrackAdmission(
            NewBulkItem(
                position=position,
                track_id=track_id,
                variant_key=variant_key,
                external_video_id=None,
                display_snapshot={},
                state=BulkItemState.FAILED,
                failure_class=BulkFailureClass.PREVIOUS_FAILURE,
                job_id=ensured.job_id,
            ),
            vanished=False,
        )
    return item(BulkItemState.ACTIVE, job_id=ensured.job_id)



def _validate_request(
    source_kind: BulkSourceKind,
    source_ref: str,
    external_tracks: Sequence[ExternalBulkTrack] | None,
    copy_track_ids: Sequence[uuid.UUID] | None = None,
) -> str:
    """Comprobaciones de entrada comunes a `create_bulk` y `preview_bulk`;
    devuelve la referencia normalizada. La foto externa es un contrato entre el
    llamador y el servicio, no un dato del usuario: un desajuste es un error de
    programación (`ValueError`), no un `4xx`.
    """
    if source_kind not in _SUPPORTED_KINDS:
        raise UnsupportedBulkSourceError(f"Tipo de lista no admitido: {source_kind.value}.")
    is_external = source_kind is BulkSourceKind.EXTERNAL_ALBUM
    if is_external and external_tracks is None and copy_track_ids is None:
        raise ValueError("external_album exige la foto de pistas (external_tracks).")
    if not is_external and (external_tracks is not None or copy_track_ids is not None):
        raise ValueError("external_tracks solo se admite con external_album.")
    return _normalize_ref(source_kind, source_ref)


def _normalize_ref(source_kind: BulkSourceKind, source_ref: str) -> str:
    """`liked` lleva siempre `'liked'`; `external_album`, `ytmusic:<browseId>`;
    playlist y álbum, un UUID canónico.
    """
    if source_kind is BulkSourceKind.LIKED:
        return LIKED_SOURCE_REF
    if source_kind is BulkSourceKind.EXTERNAL_ALBUM:
        if not source_ref.startswith(EXTERNAL_ALBUM_REF_PREFIX) or len(source_ref) == len(
            EXTERNAL_ALBUM_REF_PREFIX
        ):
            raise BulkListNotFoundError("Identificador de álbum externo no válido.")
        return source_ref
    try:
        return str(uuid.UUID(source_ref))
    except ValueError as exc:
        raise BulkListNotFoundError("Identificador de lista no válido.") from exc


def _dedupe(entries: Iterable[_BulkEntry]) -> list[_BulkEntry]:
    """Una playlist puede repetir pista; el lote la pide una vez (único
    `(bulk_id, track_id, variant_key)`). Se queda con la primera aparición. Las
    externas sin mapear se distinguen por `video_id`.
    """
    seen: set[uuid.UUID | str] = set()
    unique: list[_BulkEntry] = []
    for entry in entries:
        key = entry.video_id if isinstance(entry, ExternalBulkTrack) else entry.track_id
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique
