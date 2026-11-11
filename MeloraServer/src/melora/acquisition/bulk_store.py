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
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
    JobState,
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
    #: Sube con cada rotación (0035); contador del lote, no la revisión de una playlist.
    revision: int = 0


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
    #: Sólo los llena `list_own_download_items`, para ordenar y numerar Downloads
    #: (ADR-0028 §5.2/§5.3): `bulk.created_at` y si el dueño tiene `paused_at`.
    bulk_created_at: datetime | None = None
    owner_paused: bool = False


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
    "created_at, finished_at, cancelled_at, item_count, revision"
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
        revision=row.revision,  # type: ignore[attr-defined]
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


#: Definición única de «item vivo» de un lote (la comparten `bulk_is_in_progress`
#: y `list_idle_active_bulk_ids`; `bulk_state.derive_bulk_state` dice lo mismo
#: en Python): `deferred`, `needs_pick`, o `active` con un job no terminal. Un
#: `needs_pick` mantiene el lote vivo hasta que se resuelve o caduca. Un `active`
#: cuyo job se purgó (`job_id` NULL) no espera nada. Requiere `LEFT JOIN
#: acquisition_job AS job` y el alias `item`.
_LIVE_BULK_ITEM_SQL = f"""(
                    item.state IN ('deferred', 'needs_pick')
                    OR (item.state = 'active'
                        AND job.id IS NOT NULL
                        AND job.state NOT IN ({TERMINAL_STATES_SQL}))
                  )"""


async def bulk_is_in_progress(connection: AsyncConnection, *, bulk_id: uuid.UUID) -> bool:
    """Verdadero si el lote sigue vivo (`_LIVE_BULK_ITEM_SQL`): hay algo por
    hacer o algo que elegir.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT EXISTS (
                SELECT 1
                FROM bulk_download_item AS item
                LEFT JOIN acquisition_job AS job ON job.id = item.job_id
                WHERE item.bulk_id = :bulk_id
                  AND {_LIVE_BULK_ITEM_SQL}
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
    """Para la cancelación de un job suelto (D-237): cierra como `cancelled` los
    items `active` o `needs_pick` del usuario que apuntan a ese job **y** los
    `deferred` de su misma pista (`track_id`, `variant_key` del job). Un diferido
    no tiene `job_id` (ADR-0028 §5.1), así que sin esto el drenador lo volvería a
    pedir y la fila reaparecería tras cancelar. Siempre filtra por el `user_id`
    del lote. Devuelve cuántos.

    El estado final de los diferidos es el de `cancel_bulk_items` (sin
    `deferred_reason`). No recalcula `eff_*`: la solicitud del usuario sobre este
    job ya está retirada y los diferidos no tienen solicitud. La versión de
    descargas la sube el disparador de `bulk_download_item`.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_item AS item
            SET state = 'cancelled', deferred_reason = NULL, resolved_at = now()
            FROM bulk_download_request AS bulk
            WHERE bulk.id = item.bulk_id
              AND bulk.user_id = :user_id
              AND (
                (item.job_id = :job_id AND item.state IN ('active', 'needs_pick'))
                OR (
                  item.state = 'deferred'
                  AND (item.track_id, item.variant_key) = (
                    SELECT job.track_id, job.variant_key
                    FROM acquisition_job AS job WHERE job.id = :job_id
                  )
                )
              )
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
    lo sigue esperando. Se llama **después** de cancelar los items del lote, así que no cuenta los que se acaban de cancelar.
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
    """Pasa un lote `active` a `finished` y, en la misma transacción, asienta sus
    items `active` que ya no esperan nada: con job terminal pasan a `fulfilled`
    (job `available`) o `failed(previous_failure)`, y con `job_id` NULL (job
    purgado) a `failed(previous_failure)`. Sin esto, un lote cerrado dejaría
    items `active` para siempre. Falso si ya no estaba activo (por ejemplo,
    cancelado entre medias) **o si el lote sigue vivo** (`_LIVE_BULK_ITEM_SQL`):
    la vivacidad se mira en el propio `WHERE`, así que una carrera con una
    admisión o un `needs_pick` nuevo no puede cerrar un lote con algo por hacer.
    Lo llaman el drenador y `create_bulk`.
    """
    result = await connection.execute(
        text(
            f"""
            UPDATE bulk_download_request
            SET state = 'finished', finished_at = now()
            WHERE id = :bulk_id AND state = 'active'
              AND NOT EXISTS (
                  SELECT 1
                  FROM bulk_download_item AS item
                  LEFT JOIN acquisition_job AS job ON job.id = item.job_id
                  WHERE item.bulk_id = bulk_download_request.id
                    AND {_LIVE_BULK_ITEM_SQL}
              )
            RETURNING id
            """
        ),
        {"bulk_id": bulk_id},
    )
    if result.scalar_one_or_none() is None:
        return False
    await connection.execute(
        text(
            f"""
            UPDATE bulk_download_item AS item
            SET state = CASE WHEN job.state = 'available' THEN 'fulfilled' ELSE 'failed' END,
                failure_class = CASE WHEN job.state = 'available'
                                     THEN NULL ELSE 'previous_failure' END,
                resolved_at = now()
            FROM bulk_download_item AS same_item
            LEFT JOIN acquisition_job AS job ON job.id = same_item.job_id
            WHERE same_item.id = item.id
              AND item.bulk_id = :bulk_id
              AND item.state = 'active'
              AND (job.id IS NULL OR job.state IN ({TERMINAL_STATES_SQL}))
            """
        ),
        {"bulk_id": bulk_id},
    )
    return True


async def reopen_finished_bulk(connection: AsyncConnection, *, bulk_id: uuid.UUID) -> bool:
    """Deja el lote `active` para que el drenador pueda seguir con sus items.
    Verdadero si ya estaba activo o se reabrió; falso si no se puede: está
    `cancelled`, o `finished` y el usuario ya tiene otro lote activo para esa
    lista (`ux_bulk_download_request_one_active` solo admite uno).

    Un `finished` con un item vivo es un resto (datos viejos o una carrera);
    sin reabrirlo, un item `deferred` que salga de aquí no volvería a ser
    elegido por el drenador, que solo recorre lotes activos.
    """
    reopened = await connection.execute(
        text(
            """
            UPDATE bulk_download_request AS bulk
            SET state = 'active', finished_at = NULL
            WHERE bulk.id = :bulk_id AND bulk.state = 'finished'
              AND NOT EXISTS (
                  SELECT 1
                  FROM bulk_download_request AS other
                  WHERE other.user_id = bulk.user_id
                    AND other.source_kind = bulk.source_kind
                    AND other.source_ref = bulk.source_ref
                    AND other.state = 'active'
              )
            RETURNING bulk.id
            """
        ),
        {"bulk_id": bulk_id},
    )
    if reopened.scalar_one_or_none() is not None:
        return True
    state = await connection.scalar(
        text("SELECT state FROM bulk_download_request WHERE id = :bulk_id"), {"bulk_id": bulk_id}
    )
    return state == "active"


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


# ---------------------------------------------------------------------------
# Drenador (M14 S5a). Lo que sigue lo usa `bulk_drainer.py`, que actúa sin
# usuario de petición: por eso estas funciones no filtran por `user_id` sino que
# lo devuelven en cada candidato.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DrainCandidate:
    """Un item que el drenador puede tocar, con lo del lote que necesita."""

    item: BulkItemSnapshot
    user_id: uuid.UUID
    bulk_created_at: datetime
    created_session_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class SettleCandidate:
    """Un item `active` cuyo job ya es terminal."""

    item_id: uuid.UUID
    #: `None` si el job se purgó (`job_id` NULL): ya no espera nada.
    job_state: str | None


@dataclass(frozen=True, slots=True)
class NeedsPickCandidate:
    candidate: DrainCandidate
    #: Estado del expediente (`match_resolution.state`); `None` si ya no existe.
    resolution_state: str | None


_DRAIN_EXTRA_COLUMNS = (
    "bulk.user_id AS user_id, bulk.created_at AS bulk_created_at, "
    "bulk.created_session_id AS session_id"
)


# Un item diferido es trabajo pedido antes de la pausa: con la pausa propia
# (ADR-0028 1) el drenador no lo toca ni cuenta intento hasta "Reanudar todo".
_USER_NOT_PAUSED_SQL = """NOT EXISTS (
                      SELECT 1 FROM user_scheduler_state AS scheduler
                      WHERE scheduler.user_id = bulk.user_id
                        AND scheduler.paused_at IS NOT NULL
                  )"""


def _drain_candidate(row: object) -> DrainCandidate:
    return DrainCandidate(
        item=_item_snapshot(row),
        user_id=row.user_id,  # type: ignore[attr-defined]
        bulk_created_at=row.bulk_created_at,  # type: ignore[attr-defined]
        created_session_id=row.session_id,  # type: ignore[attr-defined]
    )


async def list_settleable_items(
    connection: AsyncConnection, *, limit: int
) -> list[SettleCandidate]:
    """Items `active` de un lote no cancelado cuyo job ya es terminal o se purgó.
    Se mira también en lotes `finished` para no dejar atrás lo que quedó varado.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT item.id AS item_id, job.state AS job_state
            FROM bulk_download_item AS item
            JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
            LEFT JOIN acquisition_job AS job ON job.id = item.job_id
            WHERE bulk.state <> 'cancelled'
              AND item.state = 'active'
              AND (job.id IS NULL OR job.state IN ({TERMINAL_STATES_SQL}))
            ORDER BY bulk.created_at, item.position
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    return [SettleCandidate(item_id=row.item_id, job_state=row.job_state) for row in result]


async def list_needs_pick_items(
    connection: AsyncConnection, *, per_user_limit: int, limit: int
) -> list[NeedsPickCandidate]:
    """Items `needs_pick` **accionables** de lotes no cancelados (también los de
    lotes ya `finished`, por si quedó alguno varado), como mucho `per_user_limit`
    por usuario y `limit` en total, por lote más antiguo y `position`.

    Accionable: el expediente ya no espera elección (resuelto, caducado o
    ausente: el drenador lo cierra) o la pista ya tiene identidad confirmada
    (el drenador lo admite). Un `needs_pick` con expediente abierto y sin
    identidad no hay nada que hacerle, y si entrara en la ventana, los de
    muchos usuarios con elecciones viejas sin resolver (que mantienen su lote
    vivo) llenarían los topes cada turno y dejarían sin revisar a los demás.
    La identidad se mira con la misma definición que
    `matching.store.confirmed_identity_of`: una fila en `track_recording`.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT * FROM (
                SELECT {_ITEM_COLUMNS}, {_DRAIN_EXTRA_COLUMNS},
                       resolution.state AS resolution_state,
                       row_number() OVER (
                           PARTITION BY bulk.user_id
                           ORDER BY bulk.created_at, item.position
                       ) AS user_rank
                FROM bulk_download_item AS item
                JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
                LEFT JOIN match_resolution AS resolution ON resolution.id = item.resolution_id
                WHERE item.state = 'needs_pick' AND bulk.state <> 'cancelled'
                  AND (
                      resolution.state IS DISTINCT FROM 'needs_choice'
                      OR EXISTS (
                          SELECT 1 FROM track_recording AS recording
                          WHERE recording.track_id = item.track_id
                      )
                  )
            ) AS ranked
            WHERE user_rank <= :per_user_limit
            ORDER BY bulk_created_at, position
            LIMIT :limit
            """
        ),
        {"per_user_limit": per_user_limit, "limit": limit},
    )
    return [NeedsPickCandidate(_drain_candidate(row), row.resolution_state) for row in result]


async def list_due_deferred_items(
    connection: AsyncConnection, *, now: datetime, per_user_limit: int
) -> list[DrainCandidate]:
    """Items `deferred(quota|daily_cap)` con pista del catálogo y
    `next_attempt_at` vencido, de lotes activos. Como mucho `per_user_limit` por
    usuario, en el orden de ADR-0028 5.2 (`position`, lote más reciente): con reparto de uno por vuelta,
    nadie puede consumir más que el tamaño del turno.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT * FROM (
                SELECT {_ITEM_COLUMNS}, {_DRAIN_EXTRA_COLUMNS},
                       row_number() OVER (
                           PARTITION BY bulk.user_id
                           ORDER BY item.position, bulk.created_at DESC, bulk.id,
                                    item.created_at, item.id
                       ) AS user_rank
                FROM bulk_download_item AS item
                JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
                WHERE bulk.state = 'active'
                  AND item.state = 'deferred'
                  AND item.deferred_reason IN ('quota', 'daily_cap')
                  AND item.track_id IS NOT NULL
                  AND (item.next_attempt_at IS NULL OR item.next_attempt_at <= :now)
                  AND {_USER_NOT_PAUSED_SQL}
            ) AS ranked
            WHERE user_rank <= :per_user_limit
            """
        ),
        {"now": now, "per_user_limit": per_user_limit},
    )
    return [_drain_candidate(row) for row in result]


async def list_due_provider_items(
    connection: AsyncConnection, *, now: datetime, per_user_limit: int
) -> list[DrainCandidate]:
    """Items `deferred` que necesitan al proveedor (S5b): `identity` con pista, y
    `materialization`/`daily_cap` **sin** pista (externas sin mapear). Mismo
    reparto y criterio de vencimiento que `list_due_deferred_items`, que se queda
    con los que solo esperan admisión.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT * FROM (
                SELECT {_ITEM_COLUMNS}, {_DRAIN_EXTRA_COLUMNS},
                       row_number() OVER (
                           PARTITION BY bulk.user_id
                           ORDER BY item.position, bulk.created_at DESC, bulk.id,
                                    item.created_at, item.id
                       ) AS user_rank
                FROM bulk_download_item AS item
                JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
                WHERE bulk.state = 'active'
                  AND item.state = 'deferred'
                  AND (
                        (item.deferred_reason = 'identity' AND item.track_id IS NOT NULL)
                     OR (item.deferred_reason IN ('materialization', 'daily_cap')
                         AND item.track_id IS NULL)
                  )
                  AND (item.next_attempt_at IS NULL OR item.next_attempt_at <= :now)
                  AND {_USER_NOT_PAUSED_SQL}
            ) AS ranked
            WHERE user_rank <= :per_user_limit
            """
        ),
        {"now": now, "per_user_limit": per_user_limit},
    )
    return [_drain_candidate(row) for row in result]


async def postpone_item(
    connection: AsyncConnection,
    *,
    item_id: uuid.UUID,
    from_state: BulkItemState,
    next_attempt_at: datetime,
    deferred_reason: BulkDeferredReason | None = None,
    count_attempt: bool = False,
) -> bool:
    """Fija `next_attempt_at` de un item `deferred` o `needs_pick` (comparar y
    cambiar sobre `from_state`; el estado no cambia). `count_attempt` suma un
    intento (fallo transitorio del proveedor); esperar al tope diario no es un
    intento. `deferred_reason` nulo conserva el motivo actual, que en un
    `needs_pick` es NULL (`ck_bulk_download_item_deferred_reason`): a ese no se
    le pasa motivo.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_item
            SET next_attempt_at = :next_attempt_at,
                attempts = attempts + CASE WHEN CAST(:count_attempt AS boolean) THEN 1 ELSE 0 END,
                deferred_reason = COALESCE(CAST(:deferred_reason AS text), deferred_reason)
            WHERE id = :item_id AND state = :from_state
              AND state IN ('deferred', 'needs_pick')
            RETURNING id
            """
        ),
        {
            "item_id": item_id,
            "from_state": from_state.value,
            "next_attempt_at": next_attempt_at,
            "count_attempt": count_attempt,
            "deferred_reason": None if deferred_reason is None else deferred_reason.value,
        },
    )
    return result.scalar_one_or_none() is not None


async def assign_track(
    connection: AsyncConnection,
    *,
    item_id: uuid.UUID,
    track_id: uuid.UUID,
    variant_key: str,
) -> bool:
    """Da pista a una externa ya materializada. Falso si otro item del mismo lote
    ya tiene esa pista (`ux_bulk_download_item_track`): el SAVEPOINT deja la
    transacción del llamante utilizable.
    """
    try:
        async with connection.begin_nested():
            await connection.execute(
                text(
                    """
                    UPDATE bulk_download_item
                    SET track_id = :track_id, variant_key = :variant_key, attempts = 0
                    WHERE id = :item_id AND track_id IS NULL
                    """
                ),
                {"item_id": item_id, "track_id": track_id, "variant_key": variant_key},
            )
    except IntegrityError:
        return False
    return True


async def sibling_for_track(
    connection: AsyncConnection,
    *,
    item_id: uuid.UUID,
    track_id: uuid.UUID,
    variant_key: str,
) -> tuple[BulkItemState, BulkFailureClass | None] | None:
    """Estado y clase de fallo del otro item del mismo lote que tiene esa pista
    (el que hizo chocar a `assign_track`), o `None` si ya no hay ninguno.
    """
    result = await connection.execute(
        text(
            """
            SELECT sibling.state, sibling.failure_class
            FROM bulk_download_item AS sibling
            JOIN bulk_download_item AS mine ON mine.bulk_id = sibling.bulk_id
            WHERE mine.id = :item_id
              AND sibling.id <> mine.id
              AND sibling.track_id = :track_id
              AND sibling.variant_key = :variant_key
            """
        ),
        {"item_id": item_id, "track_id": track_id, "variant_key": variant_key},
    )
    row = result.first()
    if row is None:
        return None
    failure_class = None if row.failure_class is None else BulkFailureClass(row.failure_class)
    return BulkItemState(row.state), failure_class


async def lock_item(connection: AsyncConnection, *, item_id: uuid.UUID) -> BulkItemSnapshot | None:
    """Relee el item y lo bloquea (`FOR UPDATE`), o `None` si ya no existe o su
    lote está cancelado. Va **después** de la clave 5 y **antes** de admitir:
    una cancelación que ganó la carrera no puede dejar una solicitud huérfana.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT {_ITEM_COLUMNS}
            FROM bulk_download_item AS item
            JOIN bulk_download_request AS bulk ON bulk.id = item.bulk_id
            WHERE item.id = :item_id AND bulk.state <> 'cancelled'
            FOR UPDATE OF item
            """
        ),
        {"item_id": item_id},
    )
    row = result.first()
    return None if row is None else _item_snapshot(row)


_FINAL_ITEM_STATES = frozenset(
    {BulkItemState.FAILED, BulkItemState.FULFILLED, BulkItemState.CANCELLED}
)


async def transition_item(
    connection: AsyncConnection,
    *,
    item_id: uuid.UUID,
    from_state: BulkItemState,
    to_state: BulkItemState,
    deferred_reason: BulkDeferredReason | None = None,
    failure_class: BulkFailureClass | None = None,
    job_id: uuid.UUID | None = None,
    resolution_id: uuid.UUID | None = None,
) -> bool:
    """Cambia el estado de un item solo si sigue en `from_state` (comparar y
    cambiar: una cancelación concurrente gana). Falso si ya no lo estaba.
    `job_id` y `resolution_id` nulos conservan lo que hubiera. Limpia
    `next_attempt_at`; `resolved_at` se sella solo al llegar a un estado final.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_item
            SET state = :to_state,
                deferred_reason = :deferred_reason,
                failure_class = :failure_class,
                job_id = COALESCE(CAST(:job_id AS uuid), job_id),
                resolution_id = COALESCE(CAST(:resolution_id AS uuid), resolution_id),
                next_attempt_at = NULL,
                resolved_at = CASE WHEN CAST(:is_final AS boolean) THEN now() ELSE NULL END
            WHERE id = :item_id AND state = :from_state
            RETURNING id
            """
        ),
        {
            "item_id": item_id,
            "from_state": from_state.value,
            "to_state": to_state.value,
            "deferred_reason": None if deferred_reason is None else deferred_reason.value,
            "failure_class": None if failure_class is None else failure_class.value,
            "job_id": job_id,
            "resolution_id": resolution_id,
            "is_final": to_state in _FINAL_ITEM_STATES,
        },
    )
    return result.scalar_one_or_none() is not None


async def repoint_active_items_from_failed_jobs(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    track_id: uuid.UUID,
    variant_key: str,
    target_job_id: uuid.UUID,
) -> int:
    """Reapunta al job destino los items `active` del usuario que apuntan a un
    job `failed` de la misma `(track_id, variant_key)` (M24c-5 §5.2.1, punto 2).

    Sin esto, un «Try again» suelto cierra la solicitud sobre el job fallido y
    el drenador asienta el item como `failed(previous_failure)` mientras el
    reintento corre. Los items ya `failed` no se tocan. Se filtra por el
    `user_id` del lote padre. Devuelve cuántos reapuntó.
    """
    result = await connection.execute(
        text(
            """
            UPDATE bulk_download_item AS item
            SET job_id = :target_job_id
            FROM bulk_download_request AS bulk, acquisition_job AS old_job
            WHERE bulk.id = item.bulk_id
              AND bulk.user_id = :user_id
              AND item.state = 'active'
              AND old_job.id = item.job_id
              AND old_job.state = 'failed'
              AND old_job.track_id = :track_id
              AND old_job.variant_key = :variant_key
            """
        ),
        {
            "user_id": user_id,
            "track_id": track_id,
            "variant_key": variant_key,
            "target_job_id": target_job_id,
        },
    )
    return result.rowcount


async def list_live_bulk_ids(connection: AsyncConnection, *, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Los lotes del usuario con algo vivo (`_LIVE_BULK_ITEM_SQL`), el criterio
    de `bulk_is_in_progress` para todos a la vez. Los usa la relectura del hub
    de tiempo real para no cargar el cuerpo de los lotes cerrados."""
    result = await connection.execute(
        text(
            f"""
            SELECT bulk.id
            FROM bulk_download_request AS bulk
            WHERE bulk.user_id = :user_id
              AND EXISTS (
                SELECT 1
                FROM bulk_download_item AS item
                LEFT JOIN acquisition_job AS job ON job.id = item.job_id
                WHERE item.bulk_id = bulk.id
                  AND {_LIVE_BULK_ITEM_SQL}
              )
            """
        ),
        {"user_id": user_id},
    )
    return [row.id for row in result]


async def list_idle_active_bulk_ids(connection: AsyncConnection) -> list[uuid.UUID]:
    """Lotes activos que ya no están vivos: el mismo criterio que
    `bulk_is_in_progress` (`_LIVE_BULK_ITEM_SQL`), para todos a la vez.
    """
    result = await connection.execute(
        text(
            f"""
            SELECT bulk.id
            FROM bulk_download_request AS bulk
            WHERE bulk.state = 'active'
              AND NOT EXISTS (
                SELECT 1
                FROM bulk_download_item AS item
                LEFT JOIN acquisition_job AS job ON job.id = item.job_id
                WHERE item.bulk_id = bulk.id
                  AND {_LIVE_BULK_ITEM_SQL}
              )
            ORDER BY bulk.created_at
            """
        )
    )
    return [row.id for row in result]


async def purge_closed_bulks(connection: AsyncConnection, *, cutoff: datetime) -> int:
    """Borra los lotes `finished` o `cancelled` cerrados antes de `cutoff`; sus
    items caen por la cascada (m14 §13.4). Devuelve cuántos lotes.
    """
    result = await connection.execute(
        text(
            """
            DELETE FROM bulk_download_request
            WHERE state IN ('finished', 'cancelled')
              AND COALESCE(finished_at, cancelled_at) < :cutoff
            RETURNING id
            """
        ),
        {"cutoff": cutoff},
    )
    return len(result.all())


async def read_user_standing(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> tuple[str, str] | None:
    """`(role, status)` de la cuenta, o `None` si ya no existe. El drenador lo
    necesita para re-comprobar el permiso (m14 §13.1) sin sesión de petición.
    """
    result = await connection.execute(
        text("SELECT role, status FROM app_user WHERE id = :user_id"), {"user_id": user_id}
    )
    row = result.first()
    return None if row is None else (row.role, row.status)


_FIND_OWN_LIVE_ITEMS_SQL = text(
    "SELECT i.track_id, i.state, i.deferred_reason "
    "FROM bulk_download_item i JOIN bulk_download_request b ON b.id = i.bulk_id "
    "WHERE i.track_id = ANY(:track_ids) AND b.user_id = :user_id AND b.state <> 'cancelled' "
    "  AND i.state IN ('deferred', 'needs_pick', 'failed')"
)


async def find_own_live_items_by_track(
    connection: AsyncConnection, *, user_id: uuid.UUID, track_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, str | None]]]:
    """`(state, deferred_reason)` de los ítems **propios** vivos, por pista (M14 §3.5).

    Una sola consulta para N pistas. El filtro `b.user_id = :user_id` es la
    frontera de D-83: el lote de otro usuario sobre la misma pista no produce
    fila. Una pista puede estar en varios lotes propios, de ahí la lista.
    `fulfilled`, `cancelled` y `active` no se traen: no aportan a la fila.
    """
    if not track_ids:
        return {}
    rows = (
        await connection.execute(
            _FIND_OWN_LIVE_ITEMS_SQL, {"user_id": user_id, "track_ids": list(track_ids)}
        )
    ).all()
    by_track: dict[uuid.UUID, list[tuple[str, str | None]]] = {}
    for row in rows:
        by_track.setdefault(row.track_id, []).append((row.state, row.deferred_reason))
    return by_track


# ---------------------------------------------------------------------------
# Lecturas de las listas (M14 S7b): `active_bulk`, `cancelled` y el estado de
# las filas externas. Todas filtran por `user_id` (D-83).
# ---------------------------------------------------------------------------


async def find_latest_bulk(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    source_kind: BulkSourceKind,
    source_ref: str,
) -> BulkSnapshot | None:
    """La solicitud más reciente del usuario para esa lista, en cualquier estado.

    «Más reciente» es `created_at` descendente (`id` desempata).
    """
    result = await connection.execute(
        text(
            f"""
            SELECT {_BULK_COLUMNS}
            FROM bulk_download_request
            WHERE user_id = :user_id
              AND source_kind = :source_kind
              AND source_ref = :source_ref
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        ),
        {"user_id": user_id, "source_kind": source_kind.value, "source_ref": source_ref},
    )
    row = result.first()
    return None if row is None else _bulk_snapshot(row)


_READ_JOB_STATES_SQL = text(
    "SELECT id, state FROM acquisition_job WHERE id = ANY(:job_ids)"
)


async def read_job_states(
    connection: AsyncConnection, *, job_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, JobState]:
    """Estado de cada job pedido; un job purgado no aparece."""
    if not job_ids:
        return {}
    rows = (await connection.execute(_READ_JOB_STATES_SQL, {"job_ids": list(job_ids)})).all()
    return {row.id: JobState(row.state) for row in rows}


_LIST_OWN_DOWNLOAD_ITEMS_SQL = text(
    f"SELECT {_ITEM_COLUMNS}, b.created_at AS bulk_created_at, "
    "  EXISTS (SELECT 1 FROM user_scheduler_state scheduler "
    "          WHERE scheduler.user_id = b.user_id AND scheduler.paused_at IS NOT NULL) "
    "    AS owner_paused "
    "FROM bulk_download_item item JOIN bulk_download_request b ON b.id = item.bulk_id "
    "WHERE b.user_id = :user_id AND b.state <> 'cancelled' "
    "  AND item.state IN ('deferred', 'needs_pick', 'failed') "
    # Un fallo ya no se lista si la pista es reproducible (misma cota que los
    # jobs fallidos, `store._LIST_OWN_FAILED_JOBS_SQL`); un item externo aún
    # sin pista no puede estarlo.
    "  AND NOT (item.state = 'failed' AND item.track_id IS NOT NULL AND EXISTS ("
    "    SELECT 1 FROM track_asset ta JOIN audio_asset a ON a.id = ta.asset_id "
    "    WHERE ta.track_id = item.track_id AND a.state = 'available')) "
    "ORDER BY b.created_at, item.position, item.id"
)


async def list_own_download_items(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> list[BulkItemSnapshot]:
    """Items **propios** diferidos, a la espera de pick o fallidos (M14 S8).

    El filtro `b.user_id = :user_id` es la frontera de D-83: el lote de otro
    usuario no produce fila. Los lotes cancelados no cuentan; los terminados
    sí mientras no se purguen (§19.3).
    """
    rows = (await connection.execute(_LIST_OWN_DOWNLOAD_ITEMS_SQL, {"user_id": user_id})).all()
    return [
        replace(
            _item_snapshot(row), bulk_created_at=row.bulk_created_at, owner_paused=row.owner_paused
        )
        for row in rows
    ]


_LIST_OWN_VIDEO_IDS_BY_TRACK_SQL = text(
    "SELECT item.track_id, item.variant_key, item.external_video_id "
    "FROM bulk_download_item item JOIN bulk_download_request b ON b.id = item.bulk_id "
    "WHERE b.user_id = :user_id AND b.state <> 'cancelled' "
    "  AND item.track_id IN :track_ids AND item.external_video_id IS NOT NULL "
    "ORDER BY (item.state = 'active'), item.created_at, item.id"
).bindparams(bindparam("track_ids", expanding=True))


class _HasTrackAndVariant(Protocol):
    track_id: uuid.UUID | None
    variant_key: str | None


def video_id_lookup_keys(
    *sources: Iterable[_HasTrackAndVariant],
) -> set[tuple[uuid.UUID, str | None]]:
    """`(track_id, variant_key)` de las filas que el llamante va a fusionar."""
    # Un pick de importación no tiene pista (M20 [DM-9]): no hay vid que buscarle por pista.
    return {
        (row.track_id, row.variant_key)
        for source in sources
        for row in source
        if row.track_id is not None
    }


async def read_own_video_ids_by_track(
    connection: AsyncConnection,
    *,
    user_id: uuid.UUID,
    keys: Collection[tuple[uuid.UUID, str | None]],
) -> dict[tuple[uuid.UUID, str | None], str]:
    """`(track_id, variant_key) -> external_video_id` de los items **propios**
    con pista, en cualquier estado salvo lote cancelado (D-83), acotado a `keys`.

    Un item `active` o `fulfilled` ya no sale de `list_own_download_items`, pero
    `assign_track` conserva su `external_video_id`; sin esto la fila del job
    pierde el vid al materializarse y el cliente ve la fila externa marcharse.
    Los items cancelados por item y los fallidos aportan su vid a propósito: la
    correspondencia vid -> pista sigue siendo cierta.

    `keys` son las claves de los jobs, picks y fallos que el llamante va a
    fusionar; sin ellas no se consulta (el coste no crece con el historial).
    Con varios vids para la misma clave gana el item `active` (el que se está
    materializando) y, entre iguales, el más reciente.
    """
    if not keys:
        return {}
    rows = (
        await connection.execute(
            _LIST_OWN_VIDEO_IDS_BY_TRACK_SQL,
            {"user_id": user_id, "track_ids": sorted({track_id for track_id, _ in keys}, key=str)},
        )
    ).all()
    wanted = set(keys)
    result: dict[tuple[uuid.UUID, str | None], str] = {}
    # El SQL ordena de menos a más preferido: la última asignación gana.
    for row in rows:
        if (row.track_id, row.variant_key) in wanted:
            result[(row.track_id, row.variant_key)] = row.external_video_id
    return result


_FIND_OWN_LIVE_ITEMS_BY_VIDEO_SQL = text(
    "SELECT i.external_video_id, i.state, i.deferred_reason "
    "FROM bulk_download_item i JOIN bulk_download_request b ON b.id = i.bulk_id "
    "WHERE i.external_video_id IN :video_ids AND b.user_id = :user_id "
    "  AND b.state <> 'cancelled' "
    "  AND i.state IN ('deferred', 'needs_pick', 'failed')"
).bindparams(bindparam("video_ids", expanding=True))


async def find_own_live_items_by_video_id(
    connection: AsyncConnection, *, user_id: uuid.UUID, video_ids: Sequence[str]
) -> dict[str, list[tuple[str, str | None]]]:
    """Como `find_own_live_items_by_track`, para filas externas sin pista (m14 §3.5)."""
    if not video_ids:
        return {}
    rows = (
        await connection.execute(
            _FIND_OWN_LIVE_ITEMS_BY_VIDEO_SQL, {"user_id": user_id, "video_ids": list(video_ids)}
        )
    ).all()
    by_video: dict[str, list[tuple[str, str | None]]] = {}
    for row in rows:
        by_video.setdefault(row.external_video_id, []).append((row.state, row.deferred_reason))
    return by_video
