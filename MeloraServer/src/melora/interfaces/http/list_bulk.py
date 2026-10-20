"""Lo que una lista (playlist, álbum, Liked, álbum externo) dice de «Download all» (M14 S7b).

`active_bulk` y el contador `cancelled` de `download_summary`, los dos del
usuario que mira (D-83): ningún lote ajeno entra aquí porque todas las lecturas
filtran por `user_id`.

**Qué lote cuenta.** El *activo* del usuario para esa lista si lo hay; si no, el
más reciente por `created_at` (cualquier estado). Hay a lo sumo un lote activo
por (usuario, lista), así que el activo es también el más reciente. Con un lote
cancelado como último, sus items `cancelled` cuentan en el resumen hasta que la
lista se vuelve a pedir (entonces el lote nuevo es el más reciente) o el lote se
purga.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition import bulk_store
from melora.acquisition.bulk_service import EXTERNAL_ALBUM_REF_PREFIX, LIKED_SOURCE_REF
from melora.acquisition.bulk_state import ACTIVE_BULK_STATES, derive_bulk_state
from melora.acquisition.models import BulkItemState, BulkSourceKind, BulkState
from melora.interfaces.http.track_row import RowAvailability


def playlist_source(playlist_id: UUID) -> tuple[BulkSourceKind, str]:
    return BulkSourceKind.PLAYLIST, str(playlist_id)


def album_source(album_id: UUID) -> tuple[BulkSourceKind, str]:
    return BulkSourceKind.ALBUM, str(album_id)


def liked_source() -> tuple[BulkSourceKind, str]:
    return BulkSourceKind.LIKED, LIKED_SOURCE_REF


def external_album_source(browse_id: str) -> tuple[BulkSourceKind, str]:
    return BulkSourceKind.EXTERNAL_ALBUM, EXTERNAL_ALBUM_REF_PREFIX + browse_id


@dataclass(frozen=True, slots=True)
class ListBulkInfo:
    """`active_bulk` ya en forma de cuerpo, y qué filas tienen su item cancelado."""

    active_bulk: dict[str, str] | None
    cancelled_track_ids: frozenset[UUID]
    cancelled_video_ids: frozenset[str]

    def count_cancelled(
        self, rows: Iterable[tuple[UUID | None, str | None, RowAvailability]]
    ) -> int:
        """Filas `(track_id, video_id, availability)` cuyo item propio está
        cancelado **y** que siguen `not_available`.

        Una fila cancelada que ya está disponible, en cola o descargando cuenta
        en su propio contador: contarla también aquí haría que el resumen sumase
        más que `total` (F5 R1c-M2).
        """
        return sum(
            1
            for track_id, video_id, availability in rows
            if availability is RowAvailability.NOT_AVAILABLE
            and (track_id in self.cancelled_track_ids or video_id in self.cancelled_video_ids)
        )


NO_BULK = ListBulkInfo(None, frozenset(), frozenset())


async def load_list_bulk_info(
    connection: AsyncConnection, *, user_id: UUID, source: tuple[BulkSourceKind, str]
) -> ListBulkInfo:
    source_kind, source_ref = source
    bulk = await bulk_store.find_active_bulk(
        connection, user_id=user_id, source_kind=source_kind, source_ref=source_ref
    )
    if bulk is None:
        bulk = await bulk_store.find_latest_bulk(
            connection, user_id=user_id, source_kind=source_kind, source_ref=source_ref
        )
    if bulk is None:
        return NO_BULK
    items = await bulk_store.list_bulk_items(connection, user_id=user_id, bulk_id=bulk.id)
    cancelled = [item for item in items if item.state is BulkItemState.CANCELLED]
    active_bulk: dict[str, str] | None = None
    # Solo un lote guardado `active` se anuncia: `cancel_bulk` y `create_bulk`
    # solo ven esos, así que anunciar uno `finished` ofrecería un botón que no
    # puede cancelar nada. El drenador reabre un `finished` con picks vivos.
    if bulk.state is BulkState.ACTIVE:
        job_states = await bulk_store.read_job_states(
            connection,
            job_ids=[item.job_id for item in items if item.job_id is not None],
        )
        derived = derive_bulk_state(bulk, items, job_states)
        if derived in ACTIVE_BULK_STATES:
            active_bulk = {"id": str(bulk.id), "state": derived.value}
    return ListBulkInfo(
        active_bulk=active_bulk,
        cancelled_track_ids=frozenset(i.track_id for i in cancelled if i.track_id is not None),
        cancelled_video_ids=frozenset(
            i.external_video_id for i in cancelled if i.external_video_id is not None
        ),
    )
