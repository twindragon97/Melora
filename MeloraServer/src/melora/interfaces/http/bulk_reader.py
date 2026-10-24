"""Lecturas de los lotes de «Download all» ya en forma de cuerpo (M14 S6).

Las rutas de `/me/bulk-downloads` no abren transacciones (patrón de
`routes/downloads.py`): lo hace esta clase, que une el lote con sus items y con
el estado de sus jobs y delega el cálculo en `acquisition/bulk_state.py`, la
definición única de «en curso». Todas las lecturas filtran por `user_id` (D-83).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store
from melora.acquisition.bulk_service import EXTERNAL_ALBUM_REF_PREFIX
from melora.acquisition.bulk_state import bulk_download_summary, derive_bulk_state
from melora.acquisition.bulk_store import BulkSnapshot
from melora.acquisition.models import BulkSourceKind
from melora.data.versioned_read import versioned_read
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp


def _source_id(bulk: BulkSnapshot) -> str:
    """El `source.id` del contrato: el `browseId` sin el prefijo interno."""
    if bulk.source_kind is BulkSourceKind.EXTERNAL_ALBUM:
        return bulk.source_ref.removeprefix(EXTERNAL_ALBUM_REF_PREFIX)
    return bulk.source_ref


@dataclass(frozen=True, slots=True)
class VersionedBulkBodies:
    version: int
    bodies: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class VersionedBulkBody:
    version: int
    body: dict[str, object]


class BulkReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_bodies(self, *, user_id: uuid.UUID) -> VersionedBulkBodies:
        """La versión y los lotes del usuario, el más reciente primero, en una
        sola transacción de lectura consistente. La retención de 30 días la
        aplica el drenador al purgar; aquí no se filtra por fecha.
        """
        try:
            async with versioned_read(self._engine, user_id=user_id) as (connection, version):
                bulks = await bulk_store.list_bulks(connection, user_id=user_id)
                bodies = [await self._body(connection, bulk) for bulk in bulks]
                return VersionedBulkBodies(version=version, bodies=bodies)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudieron leer las descargas masivas.") from exc

    async def read_body(
        self, *, user_id: uuid.UUID, bulk_id: uuid.UUID
    ) -> VersionedBulkBody | None:
        """`None` si no existe o es de otro usuario: no se distingue."""
        try:
            async with versioned_read(self._engine, user_id=user_id) as (connection, version):
                bulk = await bulk_store.read_bulk(connection, user_id=user_id, bulk_id=bulk_id)
                if bulk is None:
                    return None
                return VersionedBulkBody(version=version, body=await self._body(connection, bulk))
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la descarga masiva.") from exc

    async def body_of(self, bulk: BulkSnapshot) -> VersionedBulkBody:
        """El cuerpo de un lote que acaba de devolver el servicio, con la
        versión del usuario leída en la misma transacción nueva (ADR-0027 §4).
        """
        try:
            async with versioned_read(self._engine, user_id=bulk.user_id) as (
                connection,
                version,
            ):
                return VersionedBulkBody(version=version, body=await self._body(connection, bulk))
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la descarga masiva.") from exc

    async def read_version(self, *, user_id: uuid.UUID) -> int:
        """Sólo la versión, para respuestas de acción sin cuerpo de lote."""
        try:
            async with versioned_read(self._engine, user_id=user_id) as (_, version):
                return version
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la versión de las descargas.") from exc

    async def bodies_in(
        self, connection: AsyncConnection, *, bulk_ids: set[uuid.UUID], user_id: uuid.UUID
    ) -> dict[str, dict[str, object]]:
        """Los cuerpos de los lotes del usuario cuyo id está en `bulk_ids`, en
        la transacción de `connection` (relectura del hub de tiempo real). Un id
        que no es del usuario o ya no existe simplemente no aparece."""
        bulks = await bulk_store.list_bulks(connection, user_id=user_id)
        return {
            str(bulk.id): await self._body(connection, bulk)
            for bulk in bulks
            if bulk.id in bulk_ids
        }

    async def _body(self, connection: AsyncConnection, bulk: BulkSnapshot) -> dict[str, object]:
        items = await bulk_store.list_bulk_items(connection, user_id=bulk.user_id, bulk_id=bulk.id)
        # Siempre se cargan: un job ausente del mapa cuenta como purgado.
        job_states = await bulk_store.read_job_states(
            connection, job_ids=[item.job_id for item in items if item.job_id is not None]
        )
        return {
            "id": str(bulk.id),
            "source": {"kind": bulk.source_kind.value, "id": _source_id(bulk)},
            "state": derive_bulk_state(bulk, items, job_states).value,
            "created_at": format_contract_timestamp(bulk.created_at),
            "item_count": bulk.item_count,
            "download_summary": bulk_download_summary(bulk, items, job_states),
            "revision": bulk.revision,
        }
