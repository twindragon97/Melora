"""Lote de descarga perezoso de una importación de Spotify (M20 [DM-8], ADR-0032 §3.2).

El lote (`source_kind='playlist_import'`, `source_ref` = id del trabajo) no nace con la
importación: nace con la **primera** fila que tiene identidad, porque antes no hay pista que
descargar. Cada fila resuelta después -- por el runner o por la elección manual -- añade su
ítem mientras el lote siga `active`; si ya terminó, se pide la descarga individual de siempre.

Todo ocurre sobre la conexión y la transacción del llamante, con la clave 5 del usuario ya
tomada (`lock_active_request_quota`), como `admit_track`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition import bulk_store, store
from melora.acquisition.bulk_service import admit_track
from melora.acquisition.models import BulkSourceKind, RequesterOrigin
from melora.acquisition.service import (
    AcquisitionService,
    ActiveRequestQuotaExceededError,
    OnFailedPolicy,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
    VariantKeyMismatchError,
)

logger = logging.getLogger(__name__)

# Sólo importaciones del propio usuario que pidieron descargar. `MIN(position)` es el sitio de la
# pista en el lote: la primera fila de esa playlist que apunta al expediente.
_LIST_TARGETS_SQL = text(
    "SELECT pi.id AS import_id, pi.bulk_id, MIN(i.position) AS position "
    "FROM playlist_item i "
    "JOIN playlist_import pi ON pi.playlist_id = i.playlist_id "
    "WHERE i.resolution_id = :resolution_id AND pi.user_id = :user_id AND pi.download_requested "
    "GROUP BY pi.id, pi.bulk_id, pi.created_at ORDER BY pi.created_at, pi.id"
)

# El `UPDATE ... RETURNING` es a la vez la comprobación de «sigue activo» y el bloqueo de la fila
# del lote, así que no hay hueco entre mirar y escribir.
_JOIN_ACTIVE_BULK_SQL = text(
    "UPDATE bulk_download_request SET item_count = item_count + 1 "
    "WHERE id = :bulk_id AND state = 'active' RETURNING id"
)

_ITEM_EXISTS_SQL = text(
    "SELECT 1 FROM bulk_download_item "
    "WHERE bulk_id = :bulk_id AND track_id = :track_id AND variant_key = :variant_key"
)

_LINK_BULK_SQL = text("UPDATE playlist_import SET bulk_id = :bulk_id WHERE id = :import_id")


@dataclass(frozen=True, slots=True)
class DownloadTarget:
    """Una importación con «Descargar» marcada que tiene filas apuntando a un expediente."""

    import_id: uuid.UUID
    bulk_id: uuid.UUID | None
    position: int


async def list_download_targets(
    connection: AsyncConnection, *, resolution_id: uuid.UUID, user_id: uuid.UUID
) -> list[DownloadTarget]:
    """Importaciones del usuario cuyas filas apuntan a `resolution_id`.

    Una lista: la misma canción en dos importaciones comparte expediente (ADR-0032 §3.3), y cada
    importación tiene su lote. Se lee **antes** de rellenar las filas, porque la reutilización de un
    mapeo cambia su `resolution_id`.
    """
    rows = await connection.execute(
        _LIST_TARGETS_SQL, {"resolution_id": resolution_id, "user_id": user_id}
    )
    return [
        DownloadTarget(import_id=row.import_id, bulk_id=row.bulk_id, position=row.position)
        for row in rows
    ]


async def request_resolved_downloads(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    *,
    targets: list[DownloadTarget],
    track_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    """Pide la descarga de la pista recién resuelta en cada importación que la reclama."""
    variant_key = await store.track_variant_key(connection, track_id)
    if variant_key is None:
        return
    for target in targets:
        if not await _add_to_batch(
            acquisition, connection, target, track_id, variant_key, user_id
        ):
            await _request_individually(acquisition, connection, track_id, variant_key, user_id)


async def _add_to_batch(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    target: DownloadTarget,
    track_id: uuid.UUID,
    variant_key: str,
    user_id: uuid.UUID,
) -> bool:
    """`False` si no hay lote activo al que añadir: el llamante pide la descarga suelta."""
    bulk_id = target.bulk_id
    if bulk_id is None:
        return await _create_batch_with(acquisition, connection, target, track_id, variant_key, user_id)

    already_there = (
        await connection.execute(
            _ITEM_EXISTS_SQL,
            {"bulk_id": bulk_id, "track_id": track_id, "variant_key": variant_key},
        )
    ).first()
    if already_there is not None:
        # La misma canción dos veces en la playlist: el lote la pide una vez.
        return True
    joined = (await connection.execute(_JOIN_ACTIVE_BULK_SQL, {"bulk_id": bulk_id})).first()
    if joined is None:
        return False
    item = await admit_track(
        acquisition,
        connection,
        user_id=user_id,
        position=target.position,
        track_id=track_id,
        variant_key=variant_key,
    )
    if item is not None:
        await bulk_store.insert_items(connection, bulk_id=bulk_id, items=[item])
        await _recompute_rank(connection, user_id, item.job_id)
    return True


async def _create_batch_with(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    target: DownloadTarget,
    track_id: uuid.UUID,
    variant_key: str,
    user_id: uuid.UUID,
) -> bool:
    item = await admit_track(
        acquisition,
        connection,
        user_id=user_id,
        position=target.position,
        track_id=track_id,
        variant_key=variant_key,
    )
    if item is None:
        # Ya estaba en la pool: no hay nada que esperar, y un lote sin ítems vivos se cerraría
        # al instante. Se espera a la primera fila que sí haya que descargar.
        return True
    bulk_id = await bulk_store.insert_bulk(
        connection,
        user_id=user_id,
        source_kind=BulkSourceKind.PLAYLIST_IMPORT,
        source_ref=str(target.import_id),
        created_session_id=None,
        item_count=1,
    )
    if bulk_id is None:
        return False
    await bulk_store.insert_items(connection, bulk_id=bulk_id, items=[item])
    await connection.execute(_LINK_BULK_SQL, {"bulk_id": bulk_id, "import_id": target.import_id})
    await _recompute_rank(connection, user_id, item.job_id)
    return True


async def _recompute_rank(
    connection: AsyncConnection, user_id: uuid.UUID, job_id: uuid.UUID | None
) -> None:
    if job_id is not None:
        await store.recompute_effective_rank(connection, user_id=user_id, job_ids=[job_id])


async def _request_individually(
    acquisition: AcquisitionService,
    connection: AsyncConnection,
    track_id: uuid.UUID,
    variant_key: str,
    user_id: uuid.UUID,
) -> None:
    """La descarga de siempre, cuando el lote ya terminó.

    Que la solicitud no se admita (cuota de activas, identidad, pista desaparecida) **no** deshace
    la resolución: la fila ya tiene pista y el usuario puede pedirla a mano. Se deja constancia.
    """
    try:
        await acquisition.ensure_playable_on(
            connection,
            track_id=track_id,
            variant_key=variant_key,
            user_id=user_id,
            origin=RequesterOrigin.PLAYLIST_IMPORT,
            on_failed=OnFailedPolicy.SKIP,
        )
    except (
        ActiveRequestQuotaExceededError,
        TrackIdentityNotConfirmedError,
        TrackNotFoundError,
        VariantKeyMismatchError,
    ) as error:
        logger.info("import_batch: descarga individual no admitida (%s)", type(error).__name__)
