"""M19 S3-IT: una lectura empezada antes de una cancelación lleva una versión
estrictamente menor que la respuesta de la cancelación (ADR-0027 §4).

Es la garantía de servidor del criterio heredado de M14 («tras cancelar,
ninguna fila se queda en Matching»): el cliente descarta toda respuesta con
versión menor que la de su acción, así que el servidor debe asegurar que una
lectura cuya foto se tomó *antes* de la cancelación no pueda llevar una versión
igual o mayor que la respuesta de la cancelación.

La carrera se reproduce abriendo `versioned_read` (la foto se toma al leer la
versión), confirmando la cancelación por la ruta HTTP real mientras la lectura
sigue abierta, y comparando después.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import bulk_store, store
from melora.data.versioned_read import versioned_read
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import _insert_playlist, _insert_tracks
from tests.integration.test_bulk_downloads_http import (
    _BULKS,
    _DOWNLOADS,
    _Services,
    _bulk_body,
    _ensure,
    _get,
    _migrated,  # noqa: F401  (fixture autouse: migra y vacía las tablas)
    _post,
    _rows,
    _user,
)

pytestmark = pytest.mark.asyncio


async def _photo_job_ids(connection, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Los jobs que ve la foto abierta, por las dos fuentes de la pantalla."""
    live = await store.list_own_downloads(connection, user_id=user_id)
    items = await bulk_store.list_own_download_items(connection, user_id=user_id)
    return {row.job_id for row in live} | {item.job_id for item in items if item.job_id}


async def test_una_lectura_anterior_a_cancelar_un_job_lleva_version_menor_que_la_respuesta(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    read_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        user, headers = await _user(test_db_env, app)
        (track,) = await _insert_tracks(test_db_env, 1)
        job = await _ensure(services, user, track, "v0")
        assert [row["job_id"] for row in await _rows(app, headers)] == [str(job)]

        async with versioned_read(read_engine, user_id=user) as (connection, read_version):
            # La foto ya está tomada; la cancelación confirma con la lectura abierta.
            cancelled = await _post(app, headers, f"{_DOWNLOADS}/{job}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            cancel_version = cancelled.json()["version"]
            read_job_ids = await _photo_job_ids(connection, user)

        assert read_job_ids == {job}, "la foto anterior debe seguir viendo el job vivo"
        assert read_version < cancel_version, (
            f"la lectura anterior ({read_version}) no puede igualar ni superar a la "
            f"cancelación ({cancel_version}): el cliente la aceptaría y repintaría el job vivo"
        )

        fresh = await _get(app, headers, f"{_DOWNLOADS}?view=rows")
        assert fresh.status_code == 200, fresh.text
        assert fresh.json()["version"] >= cancel_version
        assert fresh.json()["items"] == [], "tras cancelar no debe quedar ninguna fila"
    finally:
        await read_engine.dispose()
        await services.dispose()


async def test_una_lectura_anterior_a_cancelar_un_lote_lleva_version_menor_que_la_respuesta(
    test_db_env: Settings,
) -> None:
    app = create_app()
    read_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 3)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        created = await _post(app, headers, _BULKS, _bulk_body("playlist", str(playlist)))
        assert created.status_code == 201, created.text
        bulk_id = created.json()["bulk"]["id"]
        assert await _rows(app, headers), "el lote debe dejar filas vivas antes de cancelar"

        async with versioned_read(read_engine, user_id=user) as (connection, read_version):
            cancelled = await _post(app, headers, f"{_BULKS}/{bulk_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["bulk"]["state"] == "cancelled"
            cancel_version = cancelled.json()["version"]
            read_job_ids = await _photo_job_ids(connection, user)

        assert read_job_ids, "la foto anterior debe seguir viendo las filas del lote"
        assert read_version < cancel_version, (
            f"la lectura anterior ({read_version}) no puede igualar ni superar a la "
            f"cancelación del lote ({cancel_version})"
        )

        fresh = await _get(app, headers, f"{_DOWNLOADS}?view=rows")
        assert fresh.status_code == 200, fresh.text
        assert fresh.json()["version"] >= cancel_version
        assert fresh.json()["items"] == [], "tras cancelar el lote no debe quedar ninguna fila"
    finally:
        await read_engine.dispose()
