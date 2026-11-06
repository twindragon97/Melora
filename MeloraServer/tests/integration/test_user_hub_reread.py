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

from melora.acquisition.models import JobPhase
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.downloads_feed_reader import DownloadsFeedReader
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.realtime.hub import HubEvent, HubRegistry
from melora.realtime.listener import ProgressNotice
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
        TEST_KEYRING,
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
        await registry.subscribe(user, own_inbox)
        await registry.subscribe(other_user, other_inbox)
        first = await own_inbox.next()
        assert (await other_inbox.next()).type == "downloads.snapshot"
        assert first.type == "downloads.snapshot"
        assert len(first.data["rows"]) == 1

        await acquisition.withdraw_request(job_id=job, user_id=user)
        registry.notify_downloads_changed()
        event = await own_inbox.next()

        assert event.type == "downloads.changed"
        assert event.data["version"] > first.data["version"]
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
        await registry.subscribe(user, inbox)
        assert (await inbox.next()).type == "downloads.snapshot"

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
        await registry.subscribe(user, inbox)
        assert (await inbox.next()).type == "downloads.snapshot"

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


async def test_el_progreso_llega_solo_con_el_intento_abierto_de_la_base(
    test_db_env: Settings, engine: AsyncEngine
) -> None:
    services = _Services(test_db_env)
    registry = HubRegistry(reader=DownloadsFeedReader(engine, None))
    try:
        user = await _new_user(test_db_env)
        other_user = await _new_user(test_db_env)
        (track,) = await _insert_tracks(test_db_env, 1)
        job = await _ensure(services, user, track, "v0")
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET state = 'downloading' WHERE id = :j",
            {"j": job},
        )
        await _owner_execute(
            test_db_env,
            "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id, source_ref) "
            "VALUES (gen_random_uuid(), :j, 2, 'w', 'x')",
            {"j": job},
        )
        own_inbox, other_inbox = _Inbox(), _Inbox()
        await registry.subscribe(user, own_inbox)
        await registry.subscribe(other_user, other_inbox)
        assert (await own_inbox.next()).type == "downloads.snapshot"
        assert (await other_inbox.next()).type == "downloads.snapshot"

        def notice(attempt_no: int, seq: int) -> ProgressNotice:
            return ProgressNotice(
                job_id=job,
                attempt_no=attempt_no,
                seq=seq,
                bytes_done=400,
                bytes_total=1000,
                phase=JobPhase.FETCHING,
            )

        registry.notify_progress(notice(attempt_no=1, seq=1))  # no es el intento abierto
        registry.notify_progress(notice(attempt_no=2, seq=2))
        event = await own_inbox.next()

        assert own_inbox.events.empty()
        assert event.type == "download.progress"
        assert event.data["attempt"] == 2
        assert event.data["track_id"] == str(track)
        assert event.data["percent"] == 40.0
        assert other_inbox.events.empty()
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)
        await services.dispose()
