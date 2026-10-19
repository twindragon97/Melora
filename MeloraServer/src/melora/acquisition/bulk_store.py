"""Las escrituras y lecturas de las descargas masivas (migración `0032`, M14 S2).

Mismo patrón que `acquisition/store.py`: funciones de módulo que reciben una
`AsyncConnection` ya abierta, para vivir dentro de la transacción del servicio.

Aislamiento: toda función que lee o cambia un lote recibe `user_id` y lo filtra
en el SQL (`bulk_download_item` no tiene `user_id`, así que se filtra por el
lote al que pertenece). Un usuario no puede leer ni tocar el lote de otro, ni
sabiendo su id. Las dos excepciones son `insert_items` (el lote lo creó quien
llama, en la misma transacción) y `bulk_is_in_progress` / `mark_bulk_finished`,
que usa el drenador del servidor sobre un `bulk_id` ya resuelto.

No hay aquí servicio, locks ni drenador: son piezas posteriores.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
)
from melora.acquisition.store import TERMINAL_STATES_SQL


@dataclass(frozen=True, slots=True)
class BulkSnapshot:
    id: uuid.UUID
    user_id: uuid.UUID
    source_kind: BulkSourceKind
    source_ref: str
    created_session_id: uuid.UUID | None
    state: BulkState
    created_at: datetime
    finished_at: datetime | None
    cancelled_at: datetime | None
    item_count: int


@dataclass(frozen=True, slots=True)
class BulkItemSnapshot:
    id: uuid.UUID
    bulk_id: uuid.UUID
    position: int
    track_id: uuid.UUID | None
    variant_key: str | None
    external_video_id: str | None
    display_snapshot: dict[str, object]
    job_id: uuid.UUID | None
    resolution_id: uuid.UUID | None
    state: BulkItemState
    deferred_reason: BulkDeferredReason | None
    failure_class: BulkFailureClass | None
    attempts: int
    next_attempt_at: datetime | None
    created_at: datetime
    resolved_at: datetime | None


@dataclass(frozen=True, slots=True)
class NewBulkItem:
    """Una fila por insertar. Las CHECK de `0032` exigen `track_id` o
    `external_video_id`, y `variant_key` si hay `track_id`.
    """

    position: int
    track_id: uuid.UUID | None
    variant_key: str | None
    external_video_id: str | None
    display_snapshot: dict[str, object]
    state: BulkItemState
    deferred_reason: BulkDeferredReason | None = None
    job_id: uuid.UUID | None = None
    resolution_id: uuid.UUID | None = None
    next_attempt_at: datetime | None = None
    failure_class: BulkFailureClass | None = None


_BULK_COLUMNS = (
    "id, user_id, source_kind, source_ref, created_session_id, state, "
    "created_at, finished_at, cancelled_at, item_count"
)

_ITEM_COLUMNS = (
    "item.id, item.bulk_id, item.position, item.track_id, item.variant_key, "
    "item.external_video_id, item.display_snapshot, item.job_id, item.resolution_id, "
    "item.state, item.deferred_reason, item.failure_class, item.attempts, "
    "item.next_attempt_at, item.created_at, item.resolved_at"
)

#: Estados de item que una cancelación del lote cierra (m14 §3.3).
_LIVE_ITEM_STATES_SQL = "'deferred', 'active', 'needs_pick'"


def _bulk_snapshot(row: object) -> BulkSnapshot:
    return BulkSnapshot(
        id=row.id,  # type: ignore[attr-defined]
        user_id=row.user_id,  # type: ignore[attr-defined]
        source_kind=BulkSourceKind(row.source_kind),  # type: ignore[attr-defined]
        source_ref=row.source_ref,  # type: ignore[attr-defined]
        created_session_id=row.created_session_id,  # type: ignore[attr-defined]
        state=BulkState(row.state),  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        finished_at=row.finished_at,  # type: ignore[attr-defined]
        cancelled_at=row.cancelled_at,  # type: ignore[attr-defined]
        item_count=row.item_count,  # type: ignore[attr-defined]
    )


def _item_snapshot(row: object) -> BulkItemSnapshot:
    """Convierte una fila de `bulk_download_item` (`_ITEM_COLUMNS`)."""
    deferred_reason = row.deferred_reason  # type: ignore[attr-defined]
    failure_class = row.failure_class  # type: ignore[attr-defined]
    return BulkItemSnapshot(
        id=row.id,  # type: ignore[attr-defined]
        bulk_id=row.bulk_id,  # type: ignore[attr-defined]
        position=row.position,  # type: ignore[attr-defined]
        track_id=row.track_id,  # type: ignore[attr-defined]
        variant_key=row.variant_key,  # type: ignore[attr-defined]
        external_video_id=row.external_video_id,  # type: ignore[attr-defined]
        display_snapshot=row.display_snapshot,  # type: ignore[attr-defined]
        job_id=row.job_id,  # type: ignore[attr-defined]
        resolution_id=row.resolution_id,  # type: ignore[attr-defined]
        state=BulkItemState(row.state),  # type: ignore[attr-defined]
        deferred_reason=None if deferred_reason is None else BulkDeferredReason(deferred_reason),
        failure_class=None if failure_class is None else BulkFailureClass(failure_class),
        attempts=row.attempts,  # type: ignore[attr-defined]
        next_attempt_at=row.next_attempt_at,  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        resolved_at=row.resolved_at,  # type: ignore[attr-defined]
    )


async def insert_bulk(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    source_kind: BulkSourceKind,
    source_ref: str,
    created_session_id: uuid.UUID | None,
    item_count: int,
) -> uuid.UUID | None:
    """Crea un lote `active` y devuelve su id, o `None` si el usuario ya tiene
    uno activo para esa lista (`ux_bulk_download_request_one_active`, D-217).

    `None` y no una excepción: unirse al lote existente es el camino normal
    (`find_active_bulk`), no un fallo. `ON CONFLICT DO NOTHING` no aborta la
    transacción, así que quien llama puede seguir usando la conexión.
    """
    bulk_id = uuid.uuid4()
    result = await connection.execute(
        text(
            """
            INSERT INTO bulk_download_request
                (id, user_id, source_kind, source_ref, created_session_id,
                 state, item_count)
            VALUES (:id, :user_id, :source_kind, :source_ref, :session_id,
                    'active', :item_count)
            ON CONFLICT (user_id, source_kind, source_ref) WHERE state = 'active'
            DO NOTHING
            RETURNING id
            """
        ),
        {
            "id": bulk_id,
            "user_id": user_id,
            "source_kind": source_kind.value,
            "source_ref": source_ref,
            "session_id": created_session_id,
            "item_count": item_count,
        },
    )
    return result.scalar_one_or_none()


async def insert_items(
    connection: AsyncConnection, *, bulk_id: uuid.UUID, items: Sequence[NewBulkItem]
) -> None:
    """Inserta las filas de golpe. Sin items no hace nada (un lote puede tener
    todas sus pistas ya `AVAILABLE`, que no generan fila).
    """
    if not items:
        return
    await connection.execute(
        text(
            """
            INSERT INTO bulk_download_item
                (id, bulk_id, position, track_id, variant_key, external_video_id,
                 display_snapshot, job_id, resolution_id, state, deferred_reason,
                 next_attempt_at, failure_class)
            VALUES (:id, :bulk_id, :position, :track_id, :variant_key,
                    :external_video_id, CAST(:display_snapshot AS jsonb), :job_id,
                    :resolution_id, :state, :deferred_reason, :next_attempt_at,
                    :failure_class)
            """
        ),
        [
            {
                "id": uuid.uuid4(),
                "bulk_id": bulk_id,
                "position": item.position,
                "track_id": item.track_id,
                "variant_key": item.variant_key,
                "external_video_id": item.external_video_id,
                "display_snapshot": json.dumps(item.display_snapshot),
                "job_id": item.job_id,
                "resolution_id": item.resolution_id,
                "state": item.state.value,
                "deferred_reason": (
                    None if item.deferred_reason is None else item.deferred_reason.value
                ),
                "next_attempt_at": item.next_attempt_at,
                "failure_class": (
                    None if item.failure_class is None else item.failure_class.value
                ),
            }
            for item in items
        ],
    )


async def find_active_bulk(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    source_kind: BulkSourceKind,
    source_ref: str,
) -> BulkSnapshot | None:
    result = await connection.execute(
        text(
            f"""
            SELECT {_BULK_COLUMNS}
            FROM bulk_download_request
            WHERE user_id = :user_id
              AND source_kind = :source_kind
              AND source_ref = :source_ref
              AND state = 'active'
            """
        ),
        {"user_id": user_id, "source_kind": source_kind.value, "source_ref": source_ref},
    )
    row = result.first()
    return None if row is None else _bulk_snapshot(row)


async def read_bulk(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> BulkSnapshot | None:
    """`None` si no existe **o es de otro usuario**: no se distingue."""
    result = await connection.execute(
        text(
            f"""
            SELECT {_BULK_COLUMNS}
            FROM bulk_download_request
            WHERE id = :bulk_id AND user_id = :user_id
            """
        ),
        {"bulk_id": bulk_id, "user_id": user_id},
    )
    row = result.first()
    return None if row is None else _bulk_snapshot(row)


async def list_bulks(connection: AsyncConnection, *, user_id: uuid.UUID) -> list[BulkSnapshot]:
    """Los lotes del usuario, el más reciente primero (`id` desempata)."""
    result = await connection.execute(
        text(
            f"""
            SELECT {_BULK_COLUMNS}
            FROM bulk_download_request
            WHERE user_id = :user_id
            ORDER BY created_at DESC, id DESC
            """
        ),
        {"user_id": user_id},
    )
    return [_bulk_snapshot(row) for row in result]


async def bulk_is_in_progress(connection: AsyncConnection, *, bulk_id: uuid.UUID) -> bool:
    """Verdadero si queda algo por hacer: algún item `deferred`, o `active` con
    un job no terminal. Un item `active` cuyo job se purgó (`job_id` NULL) no
    cuenta: no hay nada que espere.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT EXISTS (
                SELECT 1
                FROM bulk_download_item AS item
                LEFT JOIN acquisition_job AS job ON job.id = item.job_id
                WHERE item.bulk_id = :bulk_id
                  AND (
                    item.state = 'deferred'
                    OR (item.state = 'active'
                        AND job.id IS NOT NULL
                        AND job.state NOT IN ({TERMINAL_STATES_SQL}))
                  )
            )
            """
        ),
        {"bulk_id": bulk_id},
    )
    return bool(result.scalar_one())


async def cancel_bulk_items(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> list[uuid.UUID]:
    """Cierra como `cancelled` los items `deferred`, `active` y `needs_pick` del
    lote (si es del usuario) y devuelve los `job_id` de los que estaban
    `active`, para que el servicio retire su petición de cada job. Los items
    `failed` y `fulfilled` no se tocan.
    """
    result = await connection.execute(
        text(
            f"""
            WITH previous AS (
                SELECT item.id, item.state AS previous_state
                FROM bulk_download_item AS item
                JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
                WHERE bulk.id = :bulk_id
                  AND bulk.user_id = :user_id
                  AND item.state IN ({_LIVE_ITEM_STATES_SQL})
                FOR UPDATE OF item
            ), cancelled AS (
                UPDATE bulk_download_item AS item
                SET state = 'cancelled', deferred_reason = NULL, resolved_at = now()
                FROM previous
                WHERE item.id = previous.id
                RETURNING item.id, item.job_id, previous.previous_state
            )
            SELECT job_id FROM cancelled
            WHERE previous_state = 'active' AND job_id IS NOT NULL
            """
        ),
        {"bulk_id": bulk_id, "user_id": user_id},
    )
    return [row.job_id for row in result]


async def mark_bulk_cancelled(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> bool:
    """Pasa el lote `active` del usuario a `cancelled`. Falso si no existe, es de
    otro usuario o ya no estaba activo.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_request
            SET state = 'cancelled', cancelled_at = now()
            WHERE id = :bulk_id AND user_id = :user_id AND state = 'active'
            RETURNING id
            """
        ),
        {"bulk_id": bulk_id, "user_id": user_id},
    )
    return result.scalar_one_or_none() is not None


async def cancel_live_items_for_job(
    connection: AsyncConnection, *, user_id: uuid.UUID, job_id: uuid.UUID
) -> int:
    """Para la cancelación de un job suelto: cierra como `cancelled` los items
    `active` o `needs_pick` del usuario que apuntan a ese job. Devuelve cuántos.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_item AS item
            SET state = 'cancelled', resolved_at = now()
            FROM bulk_download_request AS bulk
            WHERE bulk.id = item.bulk_id
              AND bulk.user_id = :user_id
              AND item.job_id = :job_id
              AND item.state IN ('active', 'needs_pick')
            RETURNING item.id
            """
        ),
        {"user_id": user_id, "job_id": job_id},
    )
    return len(result.all())


async def user_has_other_live_item_on_job(
    connection: AsyncConnection, *, user_id: uuid.UUID, job_id: uuid.UUID
) -> bool:
    """Verdadero si el usuario tiene otro item vivo (`active` o `needs_pick`) en
    ese job. Sirve para no retirar su petición del job mientras otro lote suyo
    lo sigue esperando. Se llama **antes** de cancelar los items del lote.
    """
    result = await connection.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM bulk_download_item AS item
                JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
                WHERE bulk.user_id = :user_id
                  AND item.job_id = :job_id
                  AND item.state IN ('active', 'needs_pick')
            )
            """
        ),
        {"user_id": user_id, "job_id": job_id},
    )
    return bool(result.scalar_one())


async def mark_bulk_finished(connection: AsyncConnection, *, bulk_id: uuid.UUID) -> bool:
    """Pasa un lote `active` a `finished`. Falso si ya no estaba activo (por
    ejemplo, cancelado entre medias). Lo llama el drenador sin usuario de
    petición.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_request
            SET state = 'finished', finished_at = now()
            WHERE id = :bulk_id AND state = 'active'
            RETURNING id
            """
        ),
        {"bulk_id": bulk_id},
    )
    return result.scalar_one_or_none() is not None


async def list_bulk_items(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> list[BulkItemSnapshot]:
    """Los items del lote por `position`; vacío si el lote es de otro usuario."""
    result = await connection.execute(
        text(
            f"""
            SELECT {_ITEM_COLUMNS}
            FROM bulk_download_item AS item
            JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
            WHERE bulk.id = :bulk_id AND bulk.user_id = :user_id
            ORDER BY item.position, item.id
            """
        ),
        {"bulk_id": bulk_id, "user_id": user_id},
    )
    return [_item_snapshot(row) for row in result]
