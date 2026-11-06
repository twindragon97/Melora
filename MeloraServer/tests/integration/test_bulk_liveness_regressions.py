"""M14 F-IT1: regresiones de la vida de un lote (F1) contra PostgreSQL real.

Un lote está vivo si algún item está `deferred`, `needs_pick` o `active` con un
job no terminal (`bulk_store._LIVE_BULK_ITEM_SQL`). Estas pruebas fijan que
`needs_pick` mantiene vivo el lote, que `mark_bulk_finished` asienta los
`active` que ya no esperan nada y que un `needs_pick` varado en un lote
`finished` se admite y se asienta. Usuarios con prefijo `bulkfit1-`: dejan
`audit_event` y no se pueden borrar.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import bulk_store
from melora.acquisition.bulk_service import CreateBulkOutcome
from melora.acquisition.models import BulkSourceKind
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_playlist,
    _insert_tracks,
    _owner_execute,
    _owner_rows,
)
from tests.integration.test_bulk_drainer import _bulk_state, _create_playlist_bulk, _World
from tests.integration.test_bulk_list_bodies import _body, _client

pytestmark = pytest.mark.asyncio

_PASSWORD = "correcaminos-azul-42"
_LOGIN_PATH = "/api/v1/auth/login"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


@pytest.fixture
async def world(test_db_env: Settings):
    holder = _World(test_db_env, quota=5)
    yield holder
    await holder.dispose()


async def _user(settings: Settings, app: object | None = None):
    username = f"bulkfit1-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(
            username=username,
            email=f"{username}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    if app is None:
        return user_id, {}
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": username, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _one_track_bulk(settings: Settings, world: _World, user: uuid.UUID):
    (track,) = await _insert_tracks(settings, 1)
    playlist = await _insert_playlist(settings, user, [track])
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    return track, playlist, bulk_id


async def _item(settings: Settings, bulk_id: uuid.UUID) -> dict:
    rows = await _owner_rows(
        settings,
        "SELECT id, state, failure_class, job_id FROM bulk_download_item WHERE bulk_id = :b",
        {"b": bulk_id},
    )
    assert len(rows) == 1, rows
    return rows[0]


async def _make_needs_pick(
    settings: Settings, user: uuid.UUID, track: uuid.UUID, bulk_id: uuid.UUID
) -> uuid.UUID:
    """Convierte el item `active` del lote en `needs_pick`, sin identidad
    confirmada y con un expediente real en `needs_choice`.
    """
    resolution_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO match_resolution (id, target_title, target_artists, request_kind, "
        "requested_by_user_id, state, track_id) "
        "VALUES (:id, 'T', '[]'::jsonb, 'user_play', :u, 'needs_choice', :t)",
        {"id": resolution_id, "u": user, "t": track},
    )
    await _owner_execute(settings, "DELETE FROM track_recording WHERE track_id = :t", {"t": track})
    await _owner_execute(
        settings,
        "UPDATE bulk_download_item SET state = 'needs_pick', job_id = NULL, "
        "resolution_id = :r WHERE bulk_id = :b",
        {"r": resolution_id, "b": bulk_id},
    )
    return resolution_id


async def test_r1c_h1_needs_pick_mantiene_vivo_el_lote_y_al_descartar_se_cierra(
    test_db_env: Settings, world: _World
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    track, playlist, bulk_id = await _one_track_bulk(test_db_env, world, user)
    resolution_id = await _make_needs_pick(test_db_env, user, track, bulk_id)
    drainer = world.drainer()

    await drainer.run_turn()

    assert (await _item(test_db_env, bulk_id))["state"] == "needs_pick"
    assert await _bulk_state(test_db_env, bulk_id) == "active"
    body = await _body(app, headers, f"/api/v1/me/playlists/{playlist}")
    assert body["active_bulk"]["id"] == str(bulk_id)
    assert body["active_bulk"]["state"] == "waiting_for_choices"
    again = await world.bulk_service().create_bulk(
        user_id=user,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(playlist),
    )
    assert again.outcome is CreateBulkOutcome.JOINED
    assert again.bulk is not None and again.bulk.id == bulk_id

    await _owner_execute(
        test_db_env,
        "UPDATE match_resolution SET state = 'dismissed' WHERE id = :r",
        {"r": resolution_id},
    )
    await drainer.run_turn()

    item = await _item(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "pick_dismissed")
    assert await _bulk_state(test_db_env, bulk_id) == "finished"


@pytest.mark.parametrize(
    ("job_state", "expected_state", "expected_failure"),
    [("available", "fulfilled", None), ("failed", "failed", "previous_failure")],
)
async def test_r1a_h1_create_asienta_en_linea_el_lote_con_job_terminal(
    test_db_env: Settings,
    world: _World,
    job_state: str,
    expected_state: str,
    expected_failure: str | None,
) -> None:
    user, _ = await _user(test_db_env)
    _, playlist, bulk_id = await _one_track_bulk(test_db_env, world, user)
    job_id = (await _item(test_db_env, bulk_id))["job_id"]
    asset = ", resulting_asset_id = gen_random_uuid()" if job_state == "available" else ""
    await _owner_execute(
        test_db_env,
        f"UPDATE acquisition_job SET state = '{job_state}'{asset} WHERE id = :j",
        {"j": job_id},
    )
    assert (await _item(test_db_env, bulk_id))["state"] == "active"

    again = await world.bulk_service().create_bulk(
        user_id=user,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(playlist),
    )

    assert again.outcome is not CreateBulkOutcome.JOINED
    assert await _bulk_state(test_db_env, bulk_id) == "finished"
    item = await _item(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == (expected_state, expected_failure)
    leftover = await _owner_rows(
        test_db_env,
        "SELECT id FROM bulk_download_item WHERE bulk_id = :b AND state = 'active'",
        {"b": bulk_id},
    )
    assert leftover == []


async def test_r1a_l3_item_activo_con_job_purgado_se_asienta_como_fallido(
    test_db_env: Settings, world: _World
) -> None:
    user, _ = await _user(test_db_env)
    _, _, bulk_id = await _one_track_bulk(test_db_env, world, user)
    await _owner_execute(
        test_db_env,
        "UPDATE bulk_download_item SET job_id = NULL WHERE bulk_id = :b",
        {"b": bulk_id},
    )
    assert (await _item(test_db_env, bulk_id))["state"] == "active"

    await world.drainer().run_turn()

    item = await _item(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "previous_failure")
    assert await _bulk_state(test_db_env, bulk_id) == "finished"


_OLD_PICKS_PER_USER = 120
# 6 x 100 (el tope por usuario) = 600 > 500 (el tope total): con 3 usuarios la
# ventana cabría entera y la prueba no detectaría la inanición.
_OLD_PICK_USERS = 6


async def _seed_old_unresolved_picks(
    settings: Settings, user: uuid.UUID, tracks: list[uuid.UUID]
) -> None:
    """Un lote viejo con un `needs_pick` por pista, todos con expediente abierto
    y sin identidad confirmada: nada que el drenador pueda hacer con ellos.
    """
    bulk_id = uuid.uuid4()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM track_recording WHERE track_id = ANY(CAST(:t AS uuid[]))"),
                {"t": tracks},
            )
            await connection.execute(
                text(
                    "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, "
                    "state, created_at, item_count) "
                    "VALUES (:b, :u, 'playlist', :ref, 'active', now() - interval '3 days', :n)"
                ),
                {"b": bulk_id, "u": user, "ref": str(uuid.uuid4()), "n": len(tracks)},
            )
            resolutions = [uuid.uuid4() for _ in tracks]
            await connection.execute(
                text(
                    "INSERT INTO match_resolution (id, target_title, target_artists, "
                    "request_kind, requested_by_user_id, state, track_id) "
                    "VALUES (:id, 'T', '[]'::jsonb, 'user_play', :u, 'needs_choice', :t)"
                ),
                [
                    {"id": resolution, "u": user, "t": track}
                    for resolution, track in zip(resolutions, tracks)
                ],
            )
            await connection.execute(
                text(
                    "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, "
                    "variant_key, resolution_id, state) "
                    "VALUES (gen_random_uuid(), :b, :p, :t, "
                    "(SELECT variant_key FROM track WHERE id = :t), :r, 'needs_pick')"
                ),
                [
                    {"b": bulk_id, "p": position, "t": track, "r": resolution}
                    for position, (track, resolution) in enumerate(zip(tracks, resolutions))
                ],
            )
    finally:
        await engine.dispose()


async def test_r2a_n1_los_picks_viejos_sin_resolver_no_tapan_al_que_ya_tiene_identidad(
    test_db_env: Settings, world: _World
) -> None:
    pool = await _insert_tracks(test_db_env, _OLD_PICK_USERS * _OLD_PICKS_PER_USER)
    for index in range(_OLD_PICK_USERS):
        user, _ = await _user(test_db_env)
        start = index * _OLD_PICKS_PER_USER
        await _seed_old_unresolved_picks(
            test_db_env, user, pool[start : start + _OLD_PICKS_PER_USER]
        )
    # Cuarto usuario, lote más reciente: su única pista conserva la identidad
    # confirmada, así que su pick es el único accionable de toda la tabla.
    fourth, _ = await _user(test_db_env)
    (track, _, bulk_id) = await _one_track_bulk(test_db_env, world, fourth)
    await _make_needs_pick(test_db_env, fourth, track, bulk_id)
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (gen_random_uuid(), :t, :v, 'matched_manual')",
        {"t": track, "v": f"video-{track}"},
    )

    await world.drainer().run_turn()

    assert (await _item(test_db_env, bulk_id))["state"] == "active"


async def test_r1b_m1_mark_bulk_finished_no_cierra_un_lote_vivo(
    test_db_env: Settings, world: _World
) -> None:
    user, _ = await _user(test_db_env)
    track, _, bulk_id = await _one_track_bulk(test_db_env, world, user)
    await _make_needs_pick(test_db_env, user, track, bulk_id)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            assert await bulk_store.mark_bulk_finished(connection, bulk_id=bulk_id) is False
    finally:
        await engine.dispose()

    assert await _bulk_state(test_db_env, bulk_id) == "active"


async def test_r1b_m1_pick_confirmado_de_lote_finished_con_otro_activo_se_cierra_sin_reabrir(
    test_db_env: Settings, world: _World
) -> None:
    user, _ = await _user(test_db_env)
    track, playlist, bulk_id = await _one_track_bulk(test_db_env, world, user)
    await _make_needs_pick(test_db_env, user, track, bulk_id)
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (gen_random_uuid(), :t, :v, 'matched_manual')",
        {"t": track, "v": f"video-{track}"},
    )
    await _owner_execute(
        test_db_env,
        "UPDATE bulk_download_request SET state = 'finished', finished_at = now() WHERE id = :b",
        {"b": bulk_id},
    )
    other_bulk = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, item_count) "
        "SELECT :o, user_id, source_kind, source_ref, 'active', 0 "
        "FROM bulk_download_request WHERE id = :b",
        {"o": other_bulk, "b": bulk_id},
    )

    await world.drainer().run_turn()

    item = await _item(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "pick_dismissed")
    assert await _bulk_state(test_db_env, bulk_id) == "finished"


async def test_confirmada_en_lote_finished_se_admite_y_se_asienta_sin_quedar_activa(
    test_db_env: Settings, world: _World
) -> None:
    user, _ = await _user(test_db_env)
    track, _, bulk_id = await _one_track_bulk(test_db_env, world, user)
    await _make_needs_pick(test_db_env, user, track, bulk_id)
    # La identidad se confirma (la pool es compartida) con el lote ya cerrado.
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (gen_random_uuid(), :t, :v, 'matched_manual')",
        {"t": track, "v": f"video-{track}"},
    )
    await _owner_execute(
        test_db_env,
        "UPDATE bulk_download_request SET state = 'finished', finished_at = now() WHERE id = :b",
        {"b": bulk_id},
    )
    drainer = world.drainer()

    await drainer.run_turn()

    admitted = await _item(test_db_env, bulk_id)
    assert admitted["state"] == "active", admitted
    assert admitted["job_id"] is not None
    await _owner_execute(
        test_db_env,
        "UPDATE acquisition_job SET state = 'available', resulting_asset_id = gen_random_uuid() "
        "WHERE id = :j",
        {"j": admitted["job_id"]},
    )
    for _ in range(3):
        await drainer.run_turn()
        if (await _item(test_db_env, bulk_id))["state"] != "active":
            break

    settled = await _item(test_db_env, bulk_id)
    assert (settled["state"], settled["failure_class"]) == ("fulfilled", None)
    assert await _bulk_state(test_db_env, bulk_id) == "finished"
