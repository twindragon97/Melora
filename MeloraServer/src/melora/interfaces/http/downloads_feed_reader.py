"""Lectura de «mis descargas» para el hub de tiempo real (M19 S8b, spec m19 §1.2 y §1.5).

Implementa `melora.realtime.hub.DownloadsReader`. Vive aquí y no en `realtime/`
porque une piezas de `interfaces/http` (fusión de filas, cuerpo de fila, cuerpo
de lote) que `realtime/` no debe importar.

`read_user` abre **una** transacción `versioned_read` y dentro lee: la versión,
las cuatro fuentes de `view=rows`, los lotes (los vivos más los de la última
foto) y el `row_state` de las filas que han salido. Los metadatos de catálogo,
que no necesitan esa foto, se cargan fuera.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition import bulk_store, own_pause
from melora.acquisition import store as acquisition_store
from melora.acquisition.progress_projection import read_attempts_of_cached_jobs
from melora.data.versioned_read import read_download_versions, versioned_read
from melora.interfaces.http.bulk_reader import BulkReader
from melora.interfaces.http.download_rows import (
    DownloadRow,
    DownloadRowState,
    merge_download_rows,
    row_key,
)
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.local_track_search import load_track_projections
from melora.interfaces.http.routes.downloads import download_row_bodies, download_summary_body
from melora.matching import store as matching_store
from melora.media.artwork_refs import ArtworkRefs
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.hub import DownloadsReading
from melora.realtime.progress_cache import ProgressCache


class DownloadsFeedReader:
    def __init__(
        self,
        engine: AsyncEngine,
        progress_cache: ProgressCache | None,
        artwork_refs: ArtworkRefs | None = None,
    ) -> None:
        """`artwork_refs`: resuelve las carátulas de las filas externas (M27 S9c). Sin él
        esas filas salen con `artwork: null`. Las filas del *hub* van **sin firmar**: cada
        stream firma las suyas (`routes/events.py`)."""
        self._engine = engine
        self._progress_cache = progress_cache
        self._artwork_refs = artwork_refs
        self._bulk_reader = BulkReader(engine)

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        return await read_download_versions(self._engine, user_ids=user_ids)

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        async with versioned_read(self._engine, user_id=user_id) as (connection, version):
            live_jobs = await acquisition_store.list_own_downloads(connection, user_id=user_id)
            attempts = await read_attempts_of_cached_jobs(
                connection, [job.job_id for job in live_jobs], self._progress_cache
            )
            paused_by_you = bool(await own_pause.read_is_paused(connection, user_id=user_id))
            open_picks = await matching_store.list_own_open_picks(connection, user_id=user_id)
            failed_jobs = await acquisition_store.list_own_failed_jobs(
                connection, user_id=user_id
            )
            rows = merge_download_rows(
                live_jobs=live_jobs,
                batch_items=await bulk_store.list_own_download_items(connection, user_id=user_id),
                open_picks=open_picks,
                failed_jobs=failed_jobs,
                wait_state=await acquisition_store.read_instance_wait_state(
                    connection, user_id=user_id
                ),
                video_ids_by_track=await bulk_store.read_own_video_ids_by_track(
                    connection,
                    user_id=user_id,
                    keys=bulk_store.video_id_lookup_keys(
                        live_jobs, open_picks, [failed.snapshot for failed in failed_jobs]
                    ),
                ),
            )
            open_attempts = await self._open_attempts_of_downloading(connection, rows, attempts)
            current_keys = {row_key(row) for row in rows}
            gone = [key for key in previous_rows if key not in current_keys]
            removed_row_states = await self._row_states_of_gone_rows(
                connection, user_id=user_id, previous_rows=previous_rows, gone=gone
            )
            live_bulk_ids = set(await bulk_store.list_live_bulk_ids(connection, user_id=user_id))
            bulk_ids = {uuid.UUID(bulk_id) for bulk_id in previous_bulk_ids} | live_bulk_ids
            bulks = await self._bulk_reader.bodies_in(
                connection, bulk_ids=bulk_ids, user_id=user_id
            )

        async with self._engine.connect() as connection:
            track_metadata = await load_local_track_metadata(
                connection,
                sorted({row.track_id for row in rows if row.track_id is not None}, key=str),
            )
        artwork_ids = list(
            dict.fromkeys(row.artwork_id for row in rows if row.artwork_id is not None)
        )
        artwork_refs = (
            await self._artwork_refs.resolve_for_artwork_ids(artwork_ids)
            if self._artwork_refs is not None and artwork_ids
            else {}
        )
        bodies = download_row_bodies(
            rows,
            track_metadata=track_metadata,
            job_attempts=attempts,
            progress_cache=self._progress_cache,
            artwork_refs=artwork_refs,
        )
        return DownloadsReading(
            version=version,
            rows={row_key(row): body for row, body in zip(rows, bodies, strict=True)},
            summary=download_summary_body(rows),
            bulks=bulks,
            live_bulk_ids=frozenset(str(bulk_id) for bulk_id in live_bulk_ids),
            removed_row_states=removed_row_states,
            open_attempts=open_attempts,
            paused_by_you=paused_by_you,
        )

    async def _open_attempts_of_downloading(
        self,
        connection,
        rows: list[DownloadRow],
        known_attempts: Mapping[uuid.UUID, acquisition_store.JobAttempts],
    ) -> dict[uuid.UUID, int]:
        """Intento abierto de cada job en `downloading`, en la foto de la
        transacción: el hub valida con él los avisos de progreso (SA-1). Sólo
        consulta los que `known_attempts` (los jobs con aviso en caché) no trae."""
        downloading = [
            row.job.job_id
            for row in rows
            if row.job is not None and row.row_state is DownloadRowState.DOWNLOADING
        ]
        attempts = {job_id: known_attempts[job_id] for job_id in downloading if job_id in known_attempts}
        missing = [job_id for job_id in downloading if job_id not in attempts]
        attempts.update(await acquisition_store.read_job_attempts(connection, job_ids=missing))
        return {job_id: found.open for job_id, found in attempts.items() if found.open is not None}

    async def _row_states_of_gone_rows(
        self,
        connection,
        *,
        user_id: uuid.UUID,
        previous_rows: Mapping[RowKey, RowBody],
        gone: list[RowKey],
    ) -> dict[RowKey, str]:
        """`row_state` de las pistas que han salido, con `derive_row_availability`
        (vía `load_track_projections`) en la foto de la transacción. Una fila
        externa sin pista no tiene escalera que recorrer: la decide
        `compute_delta` (`not_available`)."""
        track_id_of_key = {
            key: uuid.UUID(str(previous_rows[key]["track_id"]))
            for key in gone
            if previous_rows[key].get("track_id") is not None
        }
        if not track_id_of_key:
            return {}
        projections = await load_track_projections(
            connection, user_id=user_id, track_ids=sorted(set(track_id_of_key.values()), key=str)
        )
        return {
            key: projections[track_id].availability.value
            for key, track_id in track_id_of_key.items()
        }
