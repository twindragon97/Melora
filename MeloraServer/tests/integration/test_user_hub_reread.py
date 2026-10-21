"""M19 S8b: el hub por usuario contra `melora_ci` con relectura real.

El listener está apagado en las pruebas de integración (`_realtime_off`): el aviso
`melora_downloads` se simula llamando a `notify_downloads_changed()`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.downloads_feed_reader import DownloadsFeedReader
from melora.platform.config import Settings
from melora.realtime.hub import HubEvent, HubRegistry
from tests.integration.test_bulk_download_service import (
    _insert_tracks,
    _owner_execute,
    _Services,
)
from tests.integration.test_bulk_downloads_http import _ensure, _migrated  # noqa: F401

pytestmark = pytest.mark.asyncio

TIMEOUT = 10.0


class _Inbox:
    def __init__(self) -> None:
        self.events: asyncio.Queue[HubEvent] = asyncio.Queue()

    def deliver(self, event: HubEvent) -> None:
        self.events.put_nowait(event)

    async def next(self) -> HubEvent:
        return await asyncio.wait_for(self.events.get(), TIMEOUT)


async def _new_user(settings: Settings) -> uuid.UUID:
    username = f"hub-it-{uuid.uuid4().hex[:10]}"
    return await create_user(
        settings,
        NewUser(
            username=username,
            email=f"{username}@example.test",
            password="correct horse battery staple 1",
            role=Role.LISTENER,
        ),
    )


@pytest.fixture
async def engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    created = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    yield created
    await created.dispose()


async def test_cancelar_un_job_propio_llega_como_removed_solo_al_hub_de_su_dueno(
    test_db_env: Settings, engine: AsyncEngine
) -> None:
    services = _Services(test_db_env)
    registry = HubRegistry(reader=DownloadsFeedReader(engine, None))
    try:
        user = await _new_user(test_db_env)
        other_user = await _new_user(test_db_env)
        (track,) = await _insert_tracks(test_db_env, 1)
        job = await _ensure(services, user, track, "v0")
        _, acquisition = services.make()

        own_inbox, other_inbox = _Inbox(), _Inbox()
        own_hub = registry.subscribe(user, own_inbox)
        other_hub = registry.subscribe(other_user, other_inbox)
        first = await own_hub.snapshot()
        await other_hub.snapshot()
        assert len(first.rows) == 1

        await acquisition.withdraw_request(job_id=job, user_id=user)
        registry.notify_downloads_changed()
        event = await own_inbox.next()

        assert event.type == "downloads.changed"
        assert event.data["version"] > first.version
        assert event.data["upserts"] == []
        assert event.data["removed"] == [
            {
                "track_id": str(track),
                "external_video_id": None,
                "variant_key": "v0",
                "row_state": "not_available",
            }
        ]
        assert event.data["summary"] == {
            "matching": 0,
            "queued": 0,
            "downloading": 0,
            "needs_pick": 0,
            "failed": 0,
        }
        assert other_inbox.events.empty(), "el otro usuario no ve ni un evento (D-83)"
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)
        await services.dispose()


async def test_una_fila_nueva_llega_como_upsert_con_la_forma_de_view_rows(
    test_db_env: Settings, engine: AsyncEngine
) -> None:
    services = _Services(test_db_env)
    registry = HubRegistry(reader=DownloadsFeedReader(engine, None))
    try:
        user = await _new_user(test_db_env)
        (track,) = await _insert_tracks(test_db_env, 1)
        inbox = _Inbox()
        hub = registry.subscribe(user, inbox)
        await hub.snapshot()

        job = await _ensure(services, user, track, "v0")
        registry.notify_downloads_changed()
        event = await inbox.next()

        assert event.data["removed"] == []
        (row,) = event.data["upserts"]
        assert row["job_id"] == str(job)
        assert row["track_id"] == str(track)
        assert row["row_state"] in {"matching", "queued"}
        assert {"attempt", "progress_seq", "external_video_id", "display_snapshot"} <= row.keys()
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)
        await services.dispose()


async def test_la_fila_que_sale_porque_la_pista_ya_suena_lleva_row_state_available(
    test_db_env: Settings, engine: AsyncEngine
) -> None:
    services = _Services(test_db_env)
    registry = HubRegistry(reader=DownloadsFeedReader(engine, None))
    try:
        user = await _new_user(test_db_env)
        (track,) = await _insert_tracks(test_db_env, 1)
        job = await _ensure(services, user, track, "v0")
        inbox = _Inbox()
        hub = registry.subscribe(user, inbox)
        await hub.snapshot()

        # Otro usuario (o el worker) deja audio en la pool y el job se cierra.
        asset = uuid.uuid4()
        await _owner_execute(
            test_db_env,
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, "
            "codec, bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, "
            "source_ref, acquired_at, acquired_by_source_id, state) "
            "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
            "'youtube_music', 'video-id', now(), NULL, 'available')",
            {"id": asset, "sha": uuid.uuid4().hex},
        )
        await _owner_execute(
            test_db_env,
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:t, :a, true, 'auto', now())",
            {"t": track, "a": asset},
        )
        await _owner_execute(
            test_db_env, "UPDATE acquisition_job SET state = 'cancelled' WHERE id = :j", {"j": job}
        )
        registry.notify_downloads_changed()
        event = await inbox.next()

        (removed,) = event.data["removed"]
        assert removed["track_id"] == str(track)
        assert removed["row_state"] == "available"
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)
        await services.dispose()
