"""Rotación de la cola de un lote (M15 S6b1; ADR-0028 §5.1 y §6, D-227).

Tocar un item `x` de la cola `Q` de un lote lo pone el primero del orden de
descarga: `[a, b, x, c, d]` pasa a `[x, c, d, a, b]`. Se reasigna a la secuencia
nueva **el mismo multiconjunto de `position`** que tenía `Q`; lo que está fuera
de `Q` no se mueve. Tocar el primero de `Q` no escribe nada.

Dos entradas: por item del lote (`bulk_id` + `track_id`) y por fila de descargas
(`job_id`), que resuelve el lote que gobierna su rango (`eff_bulk_id`). Toda
rotación que escribe va bajo la clave 5 y en el orden de bloqueos de ADR-0028
§2.5: items -> solicitudes -> lote; tocar el primero se resuelve antes, sin clave
ni bloqueos (R-L2). Sin HTTP ni limitador: son S6b2.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import store
from melora.acquisition.bulk_service import BulkNotFoundError
from melora.data.versioned_read import read_download_version
from melora.platform.errors import DatabaseUnavailableError, MeloraError


class DownloadRequestNotFoundError(MeloraError):
    """El usuario no tiene solicitud viva sobre el job, sea cual sea el estado
    del job (y sea o no suyo). Intención HTTP: `404`.
    """


class NotInBulkError(MeloraError):
    """La solicitud del usuario sobre el job es suelta: ningún lote la gobierna.
    Intención HTTP: `409 conflict.not_in_bulk`.
    """


class NotQueuedError(MeloraError):
    """El item no está en `Q`: pausado por el usuario, ya no en cola, con job
    `matching` (resolviendo), o suelto (rotar su lote no cambiaría su orden). Intención HTTP:
    `409 conflict.not_queued`.
    """


@dataclass(frozen=True, slots=True)
class QueueItem:
    item_id: uuid.UUID
    position: int
    job_id: uuid.UUID | None
    #: Pedida también por el camino suelto (rango -1): cuenta en `Q` para las
    #: posiciones, pero tocarla no tiene efecto sobre su orden.
    is_loose: bool


@dataclass(frozen=True, slots=True)
class RotationResult:
    revision: int
    version: int
    #: Falso si tocar el item no cambió ningún `position` (era el primero): la
    #: ruta no despierta al drenador por una rotación que no escribió.
    wrote: bool


def rotate_positions(
    queue: Sequence[QueueItem], tapped_item_id: uuid.UUID
) -> dict[uuid.UUID, int]:
    """Posiciones nuevas de los items de `queue` que cambian al tocar uno.

    `queue` viene en orden de `(position, id)`. Devuelve `{item_id: position}`
    sólo de los que se mueven; vacío si el tocado es el primero (rotación
    identidad). Las posiciones que se reparten son exactamente las de `queue`.
    """
    tapped_index = next(
        (index for index, item in enumerate(queue) if item.item_id == tapped_item_id), None
    )
    if tapped_index is None:
        raise ValueError("El item tocado no está en la cola.")
    positions = [item.position for item in queue]
    rotated = [*queue[tapped_index:], *queue[:tapped_index]]
    return {
        item.item_id: new_position
        for item, new_position in zip(rotated, positions, strict=True)
        if item.position != new_position
    }


_READ_ACTIVE_BULK_REVISION_SQL = text(
    "SELECT revision FROM bulk_download_request "
    "WHERE id = :bulk_id AND user_id = :user_id AND state = 'active'"
)

_LOCK_BULK_ITEMS_SQL = text(
    "SELECT id FROM bulk_download_item WHERE bulk_id = :bulk_id ORDER BY position, id FOR UPDATE"
)

_LOCK_OWN_REQUESTERS_SQL = text(
    "SELECT id FROM job_requester "
    "WHERE user_id = :user_id AND state IN ('active', 'paused') "
    "  AND job_id IN (SELECT job_id FROM bulk_download_item "
    "                 WHERE bulk_id = :bulk_id AND job_id IS NOT NULL) "
    "ORDER BY job_id FOR UPDATE"
)

#: `Q`: items `active` con job `queued` y solicitud propia `active`, o
#: `deferred` (también los de «Matching…», D-243: el drenador identifica por
#: `position`, así que rotarlos los identifica y admite antes) cuyo usuario no
#: esté en pausa. Una solicitud propia `paused` deja el item fuera, decida lo
#: que decida el job.
_READ_QUEUE_SQL = text(
    """
    SELECT item.id, item.position, item.job_id,
           (requester.loose_requested_at IS NOT NULL) AS is_loose
    FROM bulk_download_item AS item
    LEFT JOIN acquisition_job AS job ON job.id = item.job_id
    LEFT JOIN job_requester AS requester
           ON requester.job_id = item.job_id
          AND requester.user_id = :user_id
          AND requester.state IN ('active', 'paused')
    WHERE item.bulk_id = :bulk_id
      AND (
            (item.state = 'active' AND job.state = 'queued' AND requester.state = 'active')
         OR (item.state = 'deferred'
             AND NOT EXISTS (SELECT 1 FROM user_scheduler_state AS scheduler
                             WHERE scheduler.user_id = :user_id
                               AND scheduler.paused_at IS NOT NULL))
      )
    ORDER BY item.position, item.id
    """
)

_ITEMS_OF_TRACK_SQL = text(
    "SELECT id FROM bulk_download_item WHERE bulk_id = :bulk_id AND track_id = :track_id"
)

_ITEMS_OF_EXTERNAL_SQL = text(
    "SELECT id FROM bulk_download_item "
    "WHERE bulk_id = :bulk_id AND external_video_id = :external_video_id"
)

_OWN_REQUESTER_SQL = text(
    "SELECT state, eff_bulk_id FROM job_requester "
    "WHERE job_id = :job_id AND user_id = :user_id AND state IN ('active', 'paused')"
)

_GOVERNING_ITEM_SQL = text(
    "SELECT id FROM bulk_download_item "
    "WHERE bulk_id = :bulk_id AND job_id = :job_id "
    "  AND state IN ('deferred', 'active', 'needs_pick') "
    "ORDER BY position, id LIMIT 1"
)

_WRITE_POSITIONS_SQL = text(
    "UPDATE bulk_download_item AS item SET position = moved.new_position "
    "FROM unnest(CAST(:item_ids AS uuid[]), CAST(:positions AS integer[])) "
    "     AS moved(item_id, new_position) "
    "WHERE item.id = moved.item_id AND item.bulk_id = :bulk_id"
)

_BUMP_REVISION_SQL = text(
    "UPDATE bulk_download_request SET revision = revision + 1 "
    "WHERE id = :bulk_id AND user_id = :user_id RETURNING revision"
)


async def read_active_bulk_revision(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> int | None:
    """`revision` del lote si es del usuario y está activo; `None` si no."""
    return await connection.scalar(
        _READ_ACTIVE_BULK_REVISION_SQL, {"bulk_id": bulk_id, "user_id": user_id}
    )


async def lock_bulk_rows(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> None:
    """Items del lote por `position` y luego las solicitudes propias por `job_id`
    (ADR-0028 §2.5); el lote se bloquea al escribir `revision`.
    """
    await connection.execute(_LOCK_BULK_ITEMS_SQL, {"bulk_id": bulk_id})
    await connection.execute(_LOCK_OWN_REQUESTERS_SQL, {"bulk_id": bulk_id, "user_id": user_id})


async def read_queue(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> list[QueueItem]:
    rows = await connection.execute(
        _READ_QUEUE_SQL,
        {"bulk_id": bulk_id, "user_id": user_id},
    )
    return [
        QueueItem(item_id=row.id, position=row.position, job_id=row.job_id, is_loose=row.is_loose)
        for row in rows
    ]


async def read_item_ids_of_track(
    connection: AsyncConnection, *, bulk_id: uuid.UUID, track_id: uuid.UUID
) -> list[uuid.UUID]:
    rows = await connection.execute(_ITEMS_OF_TRACK_SQL, {"bulk_id": bulk_id, "track_id": track_id})
    return [row.id for row in rows]


async def read_item_ids_of_external(
    connection: AsyncConnection, *, bulk_id: uuid.UUID, external_video_id: str
) -> list[uuid.UUID]:
    rows = await connection.execute(
        _ITEMS_OF_EXTERNAL_SQL, {"bulk_id": bulk_id, "external_video_id": external_video_id}
    )
    return [row.id for row in rows]


@dataclass(frozen=True, slots=True)
class OwnRequester:
    is_paused: bool
    governing_bulk_id: uuid.UUID | None


async def read_own_requester(
    connection: AsyncConnection, *, user_id: uuid.UUID, job_id: uuid.UUID
) -> OwnRequester | None:
    row = (
        await connection.execute(_OWN_REQUESTER_SQL, {"job_id": job_id, "user_id": user_id})
    ).first()
    if row is None:
        return None
    return OwnRequester(is_paused=row.state == "paused", governing_bulk_id=row.eff_bulk_id)


async def read_governing_item_id(
    connection: AsyncConnection, *, bulk_id: uuid.UUID, job_id: uuid.UUID
) -> uuid.UUID | None:
    return await connection.scalar(_GOVERNING_ITEM_SQL, {"bulk_id": bulk_id, "job_id": job_id})


async def write_positions(
    connection: AsyncConnection, *, bulk_id: uuid.UUID, new_positions: dict[uuid.UUID, int]
) -> None:
    await connection.execute(
        _WRITE_POSITIONS_SQL,
        {
            "bulk_id": bulk_id,
            "item_ids": list(new_positions),
            "positions": list(new_positions.values()),
        },
    )


async def bump_revision(
    connection: AsyncConnection, *, user_id: uuid.UUID, bulk_id: uuid.UUID
) -> int:
    return int(await connection.scalar(_BUMP_REVISION_SQL, {"bulk_id": bulk_id, "user_id": user_id}))


@dataclass(frozen=True, slots=True)
class _Target:
    """Lote a rotar, su `revision` y los items que el toque puede referirse."""

    bulk_id: uuid.UUID
    revision: int
    candidate_item_ids: Sequence[uuid.UUID]


class QueueRotationService:
    def __init__(self, *, engine: AsyncEngine) -> None:
        self._engine = engine

    async def rotate_bulk_item(
        self,
        *,
        user_id: uuid.UUID,
        bulk_id: uuid.UUID,
        track_id: uuid.UUID | None = None,
        external_video_id: str | None = None,
    ) -> RotationResult:
        """Rota el lote activo poniendo primero el item de `track_id` o, si es una
        externa aún sin pista (D-243), el de `external_video_id`: exactamente uno.

        Errores en el orden de ADR-0028 §6: `BulkNotFoundError` (lote ajeno o no
        activo, o referencia que no es item del lote), `NotQueuedError`,
        `DatabaseUnavailableError`.
        """
        if (track_id is None) == (external_video_id is None):
            raise ValueError("Se exige exactamente uno de track_id o external_video_id.")
        try:
            async def resolve(connection: AsyncConnection) -> _Target:
                revision = await read_active_bulk_revision(
                    connection, user_id=user_id, bulk_id=bulk_id
                )
                if revision is None:
                    raise BulkNotFoundError(f"No existe el lote activo {bulk_id}.")
                if track_id is not None:
                    candidates = await read_item_ids_of_track(
                        connection, bulk_id=bulk_id, track_id=track_id
                    )
                else:
                    candidates = await read_item_ids_of_external(
                        connection, bulk_id=bulk_id, external_video_id=external_video_id
                    )
                if not candidates:
                    raise BulkNotFoundError("La referencia no es un item del lote.")
                return _Target(bulk_id=bulk_id, revision=revision, candidate_item_ids=candidates)

            async with self._engine.begin() as connection:
                revision, wrote = await self._rotate(connection, user_id=user_id, resolve=resolve)
            return await self._with_version(user_id=user_id, revision=revision, wrote=wrote)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo reordenar la descarga masiva.") from exc

    async def rotate_download_row(
        self, *, user_id: uuid.UUID, job_id: uuid.UUID
    ) -> RotationResult:
        """Rota el lote que gobierna la fila de descargas `job_id`.

        Errores en el orden de ADR-0028 §6: `DownloadRequestNotFoundError`
        (sin solicitud viva propia, sea cual sea el estado del job),
        `NotInBulkError` (suelta), `NotQueuedError` (pausada por el usuario o
        fuera de `Q`), `DatabaseUnavailableError`.
        """
        try:
            async def resolve(connection: AsyncConnection) -> _Target:
                requester = await read_own_requester(connection, user_id=user_id, job_id=job_id)
                if requester is None:
                    raise DownloadRequestNotFoundError(f"No hay solicitud propia sobre {job_id}.")
                if requester.governing_bulk_id is None:
                    raise NotInBulkError(f"La solicitud sobre {job_id} es suelta.")
                item_id = await read_governing_item_id(
                    connection, bulk_id=requester.governing_bulk_id, job_id=job_id
                )
                if item_id is None:
                    raise NotInBulkError(f"Ningún item vivo de un lote apunta a {job_id}.")
                if requester.is_paused:
                    raise NotQueuedError(f"La solicitud sobre {job_id} está en pausa.")
                revision = await read_active_bulk_revision(
                    connection, user_id=user_id, bulk_id=requester.governing_bulk_id
                )
                if revision is None:
                    raise NotInBulkError(f"El lote que gobierna {job_id} ya no está activo.")
                return _Target(
                    bulk_id=requester.governing_bulk_id,
                    revision=revision,
                    candidate_item_ids=[item_id],
                )

            async with self._engine.begin() as connection:
                revision, wrote = await self._rotate(connection, user_id=user_id, resolve=resolve)
            return await self._with_version(user_id=user_id, revision=revision, wrote=wrote)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo reordenar la descarga.") from exc

    async def _rotate(
        self,
        connection: AsyncConnection,
        *,
        user_id: uuid.UUID,
        resolve: Callable[[AsyncConnection], Awaitable[_Target]],
    ) -> tuple[int, bool]:
        """Aplica la rotación y devuelve la `revision` resultante y si escribió.

        Tocar el primero de `Q` no escribe ni toma la clave 5 ni bloquea filas
        (ADR-0028 §5.1, §6): se decide con una lectura sin bloqueos. Si no es el
        primero, se toma la clave 5 y se vuelve a resolver y leer bajo ella,
        porque el estado pudo cambiar; ahí el tocado aún puede haber pasado a ser
        el primero y entonces tampoco se escribe.
        """
        target = await resolve(connection)
        queue, tapped = await self._read_tapped(connection, user_id, target)
        if queue[0].item_id == tapped.item_id:
            return target.revision, False
        await store.lock_active_request_quota(connection, user_id=user_id)
        target = await resolve(connection)
        await lock_bulk_rows(connection, user_id=user_id, bulk_id=target.bulk_id)
        queue, tapped = await self._read_tapped(connection, user_id, target)
        new_positions = rotate_positions(queue, tapped.item_id)
        if not new_positions:
            return target.revision, False
        bulk_id = target.bulk_id
        await write_positions(connection, bulk_id=bulk_id, new_positions=new_positions)
        moved_job_ids = [
            item.job_id for item in queue if item.item_id in new_positions and item.job_id
        ]
        await store.recompute_effective_rank(connection, user_id=user_id, job_ids=moved_job_ids)
        return await bump_revision(connection, user_id=user_id, bulk_id=bulk_id), True

    async def _read_tapped(
        self, connection: AsyncConnection, user_id: uuid.UUID, target: _Target
    ) -> tuple[list[QueueItem], QueueItem]:
        """`Q` y el item tocado en ella; `NotQueuedError` si no está."""
        queue = await read_queue(connection, user_id=user_id, bulk_id=target.bulk_id)
        candidates = set(target.candidate_item_ids)
        tapped = next(
            (item for item in queue if item.item_id in candidates and not item.is_loose), None
        )
        if tapped is None:
            raise NotQueuedError("El item no está en la cola de descargas.")
        return queue, tapped

    async def _with_version(
        self, *, user_id: uuid.UUID, revision: int, wrote: bool
    ) -> RotationResult:
        """La versión se lee tras el `COMMIT`: los disparadores que la suben son
        diferidos, y la leída después es >= la que dejó la rotación (ADR-0027 §4).
        """
        async with self._engine.connect() as connection:
            version = await read_download_version(connection, user_id=user_id)
        return RotationResult(revision=revision, version=version, wrote=wrote)
