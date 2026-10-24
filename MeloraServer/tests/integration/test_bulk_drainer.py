"""M14 S5-IT (parte a): `BulkDrainer` contra PostgreSQL real, sin pasos de proveedor.

Cubre el SQL del almacén que hasta ahora solo había corrido contra dobles
(`list_settleable_items`, `list_needs_pick_items`, `list_due_deferred_items`,
`lock_item`, `transition_item`, `list_idle_active_bulk_ids`,
`purge_closed_bulks`, `read_user_standing`) y la clave 9.

La resolución y el proveedor son dobles que **fallan si se llaman**: si un
camino de estas pruebas tocara al proveedor, la prueba se pondría roja.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_drainer import BulkDrainer, BulkDrainSettings
from melora.acquisition.bulk_service import BulkDownloadService
from melora.acquisition.models import BulkSourceKind
from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.data.migrate import apply_migrations
from melora.identity.permission_store import PermissionStore
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _USER_PATTERN,
    _insert_playlist,
    _insert_tracks,
    _insert_user,
    _items,
    _owner_execute,
    _owner_rows,
    _requesters,
)

pytestmark = pytest.mark.asyncio


class _NoProviderCalls:
    """Resolución y proveedor de las pruebas de la parte a: llamarlos es un fallo."""

    def request(self, *args, **kwargs):
        raise AssertionError("el drenador llamó a ResolutionService.request")

    def __call__(self, *args, **kwargs):
        raise AssertionError("el drenador construyó el proveedor del catálogo")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _World:
    """Motores `NullPool` (una conexión física por uso) y fábricas de servicios."""

    def __init__(self, settings: Settings, *, quota: int | None) -> None:
        self.settings = settings
        self._quota = quota
        self._engines: list = []

    def _engine(self):
        engine = create_async_engine(self.settings.app_database_url, poolclass=NullPool)
        self._engines.append(engine)
        return engine

    def bulk_service(self) -> BulkDownloadService:
        engine = self._engine()
        acquisition = AcquisitionService(
            engine=engine,
            settings=AcquisitionSettings(max_active_requests_per_user=self._quota),
        )
        return BulkDownloadService(
            engine=engine,
            acquisition=acquisition,
            catalog=CatalogStore(engine),
            search_result_daily_cap=100,
        )

    def drainer(self, *, batch: int = 10, purge_after_days: int = 30) -> BulkDrainer:
        engine = self._engine()
        no_provider = _NoProviderCalls()
        return BulkDrainer(
            engine=engine,
            acquisition=AcquisitionService(
                engine=engine,
                settings=AcquisitionSettings(max_active_requests_per_user=self._quota),
            ),
            permission_store=PermissionStore(engine),
            settings=BulkDrainSettings(batch=batch, purge_after_days=purge_after_days),
            clock=_now,
            resolution=no_provider,  # type: ignore[arg-type]
            catalog_provider=no_provider,
            search_result_daily_cap=100,
        )

    async def dispose(self) -> None:
        for engine in self._engines:
            await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)


@pytest.fixture
async def world(test_db_env: Settings):
    holder = _World(test_db_env, quota=2)
    yield holder
    await holder.dispose()


async def _create_playlist_bulk(bulk_service: BulkDownloadService, user, playlist):
    created = await bulk_service.create_bulk(
        user_id=user,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(playlist),
    )
    assert created.bulk is not None
    return created.bulk.id


async def _finish_active_jobs(settings: Settings) -> None:
    """Simula al worker: los jobs de items `active` pasan a `available`."""
    await _owner_execute(
        settings,
        "UPDATE acquisition_job SET state = 'available', resulting_asset_id = gen_random_uuid() "
        "WHERE id IN (SELECT job_id FROM bulk_download_item WHERE state = 'active')",
    )


async def _bulk_state(settings: Settings, bulk_id: uuid.UUID) -> str | None:
    rows = await _owner_rows(
        settings, "SELECT state FROM bulk_download_request WHERE id = :b", {"b": bulk_id}
    )
    return rows[0]["state"] if rows else None


async def test_i15_cuota_dos_con_cinco_pistas_se_admite_en_orden_sin_fallos(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "i15")
    tracks = await _insert_tracks(test_db_env, 5)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    drainer = world.drainer()

    inicial = await _items(test_db_env, bulk_id)
    assert [item["state"] for item in inicial] == ["active", "active", "deferred", "deferred", "deferred"]
    assert all(item["deferred_reason"] == "quota" for item in inicial[2:])

    admitted_at_turn: dict[int, int] = {}
    for turn in range(1, 11):
        await _finish_active_jobs(test_db_env)
        await drainer.run_turn()
        items = await _items(test_db_env, bulk_id)
        assert all(item["state"] != "failed" for item in items), items
        for position, item in enumerate(items):
            if position >= 2 and item["state"] != "deferred":
                admitted_at_turn.setdefault(position, turn)
        if await _bulk_state(test_db_env, bulk_id) == "finished":
            break

    items = await _items(test_db_env, bulk_id)
    assert [item["state"] for item in items] == ["fulfilled"] * 5, items
    assert await _bulk_state(test_db_env, bulk_id) == "finished"
    # En orden de `position`: nunca una posición mayor admitida antes que una menor.
    assert sorted(admitted_at_turn) == [2, 3, 4]
    assert admitted_at_turn[2] <= admitted_at_turn[3] <= admitted_at_turn[4], admitted_at_turn
    assert admitted_at_turn[2] < admitted_at_turn[4], admitted_at_turn


async def test_clave_9_ocupada_el_turno_se_salta_sin_tocar_nada(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "k9")
    tracks = await _insert_tracks(test_db_env, 4)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    await _finish_active_jobs(test_db_env)
    before = await _items(test_db_env, bulk_id)
    drainer = world.drainer()

    holder = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with holder.connect() as held:
            async with held.begin():
                await held.execute(text("SELECT pg_advisory_lock(9, 0)"))
                try:
                    skipped = await drainer.run_turn()
                    assert skipped.lock_skipped is True
                    assert await _items(test_db_env, bulk_id) == before
                finally:
                    await held.execute(text("SELECT pg_advisory_unlock(9, 0)"))
    finally:
        await holder.dispose()

    worked = await drainer.run_turn()
    assert worked.lock_skipped is False
    assert worked.fulfilled == 2
    assert worked.admitted == 2
    assert await _items(test_db_env, bulk_id) != before


async def test_dos_drenadores_a_la_vez_no_tratan_ningun_item_dos_veces(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "dos")
    tracks = await _insert_tracks(test_db_env, 5)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    await _finish_active_jobs(test_db_env)

    first, second = await asyncio.gather(world.drainer().run_turn(), world.drainer().run_turn())

    assert first.fulfilled + second.fulfilled == 2
    assert first.admitted + second.admitted == 2
    items = await _items(test_db_env, bulk_id)
    assert [item["state"] for item in items] == [
        "fulfilled", "fulfilled", "active", "active", "deferred"
    ], items
    # Un job y un solicitante por pista admitida: 2 asentadas + 2 nuevas.
    requesters = await _requesters(test_db_env, user)
    assert len(requesters) == 4
    assert len({row["job_id"] for row in requesters}) == 4


async def test_permiso_retirado_cancela_el_item_diferido_y_no_admite(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "perm")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    await _owner_execute(
        test_db_env,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'downloads.request', false, now())",
        {"u": user},
    )
    jobs_before = await _owner_rows(test_db_env, "SELECT id FROM acquisition_job")

    result = await world.drainer().run_turn()

    assert result.cancelled_permission_revoked == 1
    assert result.admitted == 0
    items = await _owner_rows(
        test_db_env,
        "SELECT state, failure_class, deferred_reason, job_id FROM bulk_download_item "
        "WHERE bulk_id = :b ORDER BY position",
        {"b": bulk_id},
    )
    assert items[2]["state"] == "cancelled"
    assert items[2]["failure_class"] == "permission_revoked"
    assert items[2]["deferred_reason"] is None and items[2]["job_id"] is None
    assert [item["state"] for item in items[:2]] == ["active", "active"]
    assert await _owner_rows(test_db_env, "SELECT id FROM acquisition_job") == jobs_before


async def test_usuario_desactivado_cancela_el_item_diferido(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "off")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    await _owner_execute(
        test_db_env, "UPDATE app_user SET status = 'disabled' WHERE id = :u", {"u": user}
    )

    result = await world.drainer().run_turn()

    assert result.cancelled_permission_revoked == 1 and result.admitted == 0
    items = await _owner_rows(
        test_db_env,
        "SELECT state, failure_class FROM bulk_download_item WHERE bulk_id = :b ORDER BY position",
        {"b": bulk_id},
    )
    assert (items[2]["state"], items[2]["failure_class"]) == ("cancelled", "permission_revoked")


async def test_reparto_una_por_usuario_y_vuelta_con_batch_dos(test_db_env: Settings) -> None:
    holder = _World(test_db_env, quota=1)
    try:
        user_a = await _insert_user(test_db_env, "rr-a")
        user_b = await _insert_user(test_db_env, "rr-b")
        playlist_a = await _insert_playlist(
            test_db_env, user_a, await _insert_tracks(test_db_env, 3)
        )
        playlist_b = await _insert_playlist(
            test_db_env, user_b, await _insert_tracks(test_db_env, 3)
        )
        bulk_a = await _create_playlist_bulk(holder.bulk_service(), user_a, playlist_a)
        bulk_b = await _create_playlist_bulk(holder.bulk_service(), user_b, playlist_b)
        for bulk_id in (bulk_a, bulk_b):
            assert [i["state"] for i in await _items(test_db_env, bulk_id)] == [
                "active", "deferred", "deferred"
            ]
        await _finish_active_jobs(test_db_env)

        result = await holder.drainer(batch=2).run_turn()

        assert result.fulfilled == 2 and result.admitted == 2
        for bulk_id in (bulk_a, bulk_b):
            states = [i["state"] for i in await _items(test_db_env, bulk_id)]
            assert states == ["fulfilled", "active", "deferred"], (bulk_id, states)
    finally:
        await holder.dispose()


async def _insert_closed_bulk(
    settings: Settings, user: uuid.UUID, track: uuid.UUID, *, source_ref: str, closed_ago: timedelta
) -> uuid.UUID:
    bulk_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count, created_at, finished_at) "
        "VALUES (:id, :u, 'liked', :ref, 'finished', 1, :created, :closed)",
        {"id": bulk_id, "u": user, "ref": source_ref, "created": _now() - closed_ago - timedelta(hours=1), "closed": _now() - closed_ago},
    )
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item "
        "(id, bulk_id, position, track_id, variant_key, state) "
        "VALUES (:id, :b, 0, :t, 'v0', 'fulfilled')",
        {"id": uuid.uuid4(), "b": bulk_id, "t": track},
    )
    return bulk_id


async def test_purga_borra_el_lote_cerrado_hace_mas_de_30_dias_y_conserva_el_de_29(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "purga")
    (track,) = await _insert_tracks(test_db_env, 1)
    old = await _insert_closed_bulk(
        test_db_env, user, track, source_ref="old", closed_ago=timedelta(days=30, hours=1)
    )
    recent = await _insert_closed_bulk(
        test_db_env, user, track, source_ref="recent", closed_ago=timedelta(days=29)
    )

    result = await world.drainer().run_turn()

    assert result.bulks_purged == 1
    assert await _bulk_state(test_db_env, old) is None
    assert await _items(test_db_env, old) == []
    assert await _bulk_state(test_db_env, recent) == "finished"
    assert len(await _items(test_db_env, recent)) == 1


async def _insert_needs_pick(
    settings: Settings, user: uuid.UUID, track: uuid.UUID, *, resolution_state: str
) -> tuple[uuid.UUID, uuid.UUID]:
    """Un lote activo con un item `needs_pick` sobre una pista **sin identidad**."""
    await _owner_execute(settings, "DELETE FROM track_recording WHERE track_id = :t", {"t": track})
    resolution_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO match_resolution "
        "(id, target_title, target_artists, request_kind, requested_by_user_id, state, track_id) "
        "VALUES (:id, 'T', '[]'::jsonb, 'import', :u, :state, :t)",
        {"id": resolution_id, "u": user, "state": resolution_state, "t": track},
    )
    bulk_id, item_id = uuid.uuid4(), uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, 'liked', 'liked', 'active', 1)",
        {"id": bulk_id, "u": user},
    )
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item "
        "(id, bulk_id, position, track_id, variant_key, resolution_id, state) "
        "VALUES (:id, :b, 0, :t, 'v0', :r, 'needs_pick')",
        {"id": item_id, "b": bulk_id, "t": track, "r": resolution_id},
    )
    return bulk_id, item_id


@pytest.mark.parametrize("closed_state", ["dismissed", "expired"])
async def test_needs_pick_con_expediente_cerrado_sin_identidad_falla_pick_dismissed(
    test_db_env: Settings, world: _World, closed_state: str
) -> None:
    user = await _insert_user(test_db_env, f"pick-{closed_state}")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, item_id = await _insert_needs_pick(
        test_db_env, user, track, resolution_state=closed_state
    )

    result = await world.drainer().run_turn()

    assert result.failed == 1 and result.admitted == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert item["state"] == "failed"
    rows = await _owner_rows(
        test_db_env, "SELECT failure_class FROM bulk_download_item WHERE id = :i", {"i": item_id}
    )
    assert rows[0]["failure_class"] == "pick_dismissed"


async def test_needs_pick_con_expediente_abierto_se_deja_como_esta(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "pick-open")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, _ = await _insert_needs_pick(
        test_db_env, user, track, resolution_state="needs_choice"
    )

    result = await world.drainer().run_turn()

    assert result.failed == 0 and result.admitted == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert item["state"] == "needs_pick"


async def test_needs_pick_cuya_identidad_se_confirma_mientras_tanto_se_admite(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "pick-ok")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, _ = await _insert_needs_pick(
        test_db_env, user, track, resolution_state="needs_choice"
    )
    # Otro usuario confirma la identidad: la pool es compartida.
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (:id, :t, :v, 'matched_manual')",
        {"id": uuid.uuid4(), "t": track, "v": f"video-{track}"},
    )

    result = await world.drainer().run_turn()

    assert result.admitted == 1 and result.failed == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert item["state"] == "active" and item["job_id"] is not None
    assert len(await _requesters(test_db_env, user)) == 1


async def test_con_batch_uno_la_ventana_sql_toma_la_position_mas_baja(
    test_db_env: Settings, world: _World
) -> None:
    """Con `batch=1` el límite por usuario (`user_rank <= 1`) se aplica en SQL,
    antes de que `_in_admission_order` reordene en Python: aquí sí importa el
    `ORDER BY` de `list_due_deferred_items`.
    """
    user = await _insert_user(test_db_env, "ventana")
    tracks = await _insert_tracks(test_db_env, 5)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk_id = await _create_playlist_bulk(world.bulk_service(), user, playlist)
    await _finish_active_jobs(test_db_env)

    result = await world.drainer(batch=1).run_turn()

    assert result.admitted == 1
    states = [item["state"] for item in await _items(test_db_env, bulk_id)]
    assert states == ["fulfilled", "fulfilled", "active", "deferred", "deferred"], states
