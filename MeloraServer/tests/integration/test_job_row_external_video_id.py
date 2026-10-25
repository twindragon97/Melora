"""M15 X14 (X10 y X13): la fila del job conserva el `external_video_id` de su item.

Contra PostgreSQL real, sin mocks del SQL. Cuando el drenador materializa un item
externo, el item pasa a `active` y sale de la proyección; su job vivo debe seguir
llevando el vid, tanto por REST (`GET /me/downloads?view=rows`) como por el lector
de tiempo real (`DownloadsFeedReader.read_user`).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_service import ExternalBulkTrack
from melora.interfaces.http.app import create_app
from melora.interfaces.http.downloads_feed_reader import DownloadsFeedReader
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import _insert_tracks, _owner_execute, _owner_rows
from tests.integration.test_bulk_downloads_http import _rows, _user
from tests.integration.test_bulk_drainer_provider import (
    _create_external,
    _migrated,  # noqa: F401  (fixture autouse: migra y vacía)
    _World,
    world,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.asyncio


async def _variant_of(settings: Settings, track_id: uuid.UUID) -> str:
    rows = await _owner_rows(settings, "SELECT variant_key FROM track WHERE id = :t", {"t": track_id})
    return rows[0]["variant_key"]


async def _live_job(settings: Settings, user: uuid.UUID, track_id: uuid.UUID) -> uuid.UUID:
    job_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, first_eligible_at) "
        "SELECT :j, id, variant_key, 'queued', now(), now() FROM track WHERE id = :t",
        {"j": job_id, "t": track_id},
    )
    await _owner_execute(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (:id, :j, :u, 'explicit_download', 'active')",
        {"id": uuid.uuid4(), "j": job_id, "u": user},
    )
    return job_id


async def _bulk(settings: Settings, user: uuid.UUID, state: str = "active") -> uuid.UUID:
    bulk_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, 'liked', 'liked', :s, 1)",
        {"id": bulk_id, "u": user, "s": state},
    )
    return bulk_id


async def _item(
    settings: Settings, bulk_id: uuid.UUID, track_id: uuid.UUID, video_id: str,
    *, state: str, age_minutes: int, position: int,
) -> None:
    """Item con pista y vid; `state` fuera de `active` se siembra como `failed`."""
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item "
        "(id, bulk_id, position, track_id, variant_key, external_video_id, state, created_at) "
        "SELECT :id, :b, :p, t.id, t.variant_key, :v, :s, now() - make_interval(mins => :age) "
        "FROM track t WHERE t.id = :t",
        {"id": uuid.uuid4(), "b": bulk_id, "p": position, "t": track_id, "v": video_id,
         "s": state, "age": age_minutes},
    )


async def _read_realtime(settings: Settings, user: uuid.UUID) -> dict:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        reading = await DownloadsFeedReader(engine, None).read_user(
            user, previous_rows={}, previous_bulk_ids=[]
        )
    finally:
        await engine.dispose()
    return reading.rows


def _job_rows_of(rows, track_id: uuid.UUID) -> list[dict]:
    return [r for r in rows if str(r.get("track_id")) == str(track_id)]


async def _rest_video_ids(app, headers, track_id: uuid.UUID) -> list:
    return [r["external_video_id"] for r in _job_rows_of(await _rows(app, headers), track_id)]


async def _realtime_video_ids(settings: Settings, user: uuid.UUID, track_id: uuid.UUID) -> list:
    rows = await _read_realtime(settings, user)
    return [b["external_video_id"] for b in _job_rows_of(rows.values(), track_id)]


async def test_x14_materializar_con_el_drenador_el_job_conserva_el_vid_en_rest_y_tiempo_real(
    test_db_env: Settings, world: _World  # noqa: F811
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    await _create_external(
        world, user, [ExternalBulkTrack(video_id="vidx14drain", display_snapshot={"title": "X"})]
    )

    await world.drainer().run_turn()

    items = await _owner_rows(
        test_db_env, "SELECT track_id, state FROM bulk_download_item WHERE external_video_id = 'vidx14drain'"
    )
    assert [i["state"] for i in items] == ["active"]
    track_id = items[0]["track_id"]

    assert await _rest_video_ids(app, headers, track_id) == ["vidx14drain"]
    assert await _realtime_video_ids(test_db_env, user, track_id) == ["vidx14drain"]


async def test_x14_con_dos_vids_gana_el_item_active_aunque_haya_otros_mas_nuevos(
    test_db_env: Settings,
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    (track_id,) = await _insert_tracks(test_db_env, 1)
    await _live_job(test_db_env, user, track_id)
    bulk_id = await _bulk(test_db_env, user)
    await _item(test_db_env, bulk_id, track_id, "vidactivo01", state="active", age_minutes=30, position=0)
    await _item(test_db_env, await _bulk(test_db_env, user, "finished"), track_id, "vidviejo001", state="cancelled", age_minutes=60, position=1)
    await _item(test_db_env, await _bulk(test_db_env, user, "finished"), track_id, "vidnuevo001", state="cancelled", age_minutes=1, position=2)

    assert await _rest_video_ids(app, headers, track_id) == ["vidactivo01"]
    assert await _realtime_video_ids(test_db_env, user, track_id) == ["vidactivo01"]


async def test_x14_el_vid_de_otro_usuario_no_aparece_en_mi_fila(test_db_env: Settings) -> None:
    app = create_app()
    me, headers = await _user(test_db_env, app)
    other, _ = await _user(test_db_env, app)
    (track_id,) = await _insert_tracks(test_db_env, 1)
    await _live_job(test_db_env, me, track_id)
    await _item(test_db_env, await _bulk(test_db_env, me), track_id, "vidmio000001",
                state="active", age_minutes=10, position=0)
    await _item(test_db_env, await _bulk(test_db_env, other), track_id, "vidajeno0001",
                state="active", age_minutes=1, position=0)

    assert await _rest_video_ids(app, headers, track_id) == ["vidmio000001"]
    assert await _realtime_video_ids(test_db_env, me, track_id) == ["vidmio000001"]


async def test_x14_sin_item_propio_la_fila_del_job_no_lleva_vid(test_db_env: Settings) -> None:
    app = create_app()
    me, headers = await _user(test_db_env, app)
    other, _ = await _user(test_db_env, app)
    (track_id,) = await _insert_tracks(test_db_env, 1)
    await _live_job(test_db_env, me, track_id)
    await _item(test_db_env, await _bulk(test_db_env, other), track_id, "vidajeno0002",
                state="active", age_minutes=1, position=0)

    assert await _rest_video_ids(app, headers, track_id) == [None]
    assert await _realtime_video_ids(test_db_env, me, track_id) == [None]
