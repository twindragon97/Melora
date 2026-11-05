"""M22b I2d: aviso `melora_loved_sync` real, relectura `read_loved_sync` con el rol app y listener de extremo a extremo."""

from __future__ import annotations

import asyncio
import json
import uuid

from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL, notify_loved_sync_changed
from melora.platform.config import Settings
from melora.realtime.hub import LASTFM_LOVED_SYNC_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.lifecycle import build_realtime_runtime
from melora.realtime.listener import RealtimeListener, connect_with_app_role
from tests.integration.test_scrobble_outbox_store import (  # noqa: F401
    _migrated,
    _user,
    owner_engine,
    users,
    worker_engine,
)

TIMEOUT = 5.0


class NoReads:
    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids):  # pragma: no cover
        raise AssertionError("no debe releer descargas")

    async def read_versions(self, user_ids):  # pragma: no cover
        raise AssertionError("no debe leer versiones")


class Subscriber:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)


async def _eventually(predicate) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not predicate():
            await asyncio.sleep(0.02)


async def _loved_sync_row(owner_engine, user_id: uuid.UUID) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id})


async def _set_auth_error(owner_engine, user_id: uuid.UUID) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(text("UPDATE lastfm_link SET status = 'auth_error' WHERE user_id = :u"), {"u": user_id})


async def _cleanup_loved_sync(owner_engine, user_ids: list[uuid.UUID]) -> None:
    async with owner_engine.begin() as connection:
        for user_id in user_ids:
            await connection.execute(text("DELETE FROM lastfm_loved_sync WHERE user_id = :u"), {"u": user_id})


async def test_el_aviso_llega_por_listen_con_solo_el_user_id(
    test_db_env: Settings, owner_engine, users  # noqa: F811
) -> None:
    user_id = await _user(test_db_env, owner_engine, users)
    app_engine = create_app_engine(test_db_env)
    payloads: list[str] = []
    raw_listener = await connect_with_app_role(test_db_env)
    try:
        await raw_listener.add_listener(LOVED_SYNC_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))
        await notify_loved_sync_changed(app_engine, user_id)
        await _eventually(lambda: payloads)
        assert [json.loads(payload) for payload in payloads] == [{"user_id": str(user_id)}]
    finally:
        await raw_listener.close()
        await app_engine.dispose()


async def test_read_loved_sync_devuelve_a_cada_uno_solo_su_estado(
    test_db_env: Settings, owner_engine, users  # noqa: F811
) -> None:
    importing_id = await _user(test_db_env, owner_engine, users)
    paused_id = await _user(test_db_env, owner_engine, users)
    unlinked_id = await _user(test_db_env, owner_engine, users, linked=False)
    ghost_id = uuid.uuid4()
    await _loved_sync_row(owner_engine, importing_id)
    await _set_auth_error(owner_engine, paused_id)
    app_engine = create_app_engine(test_db_env)
    try:
        runtime = build_realtime_runtime(settings=test_db_env, engine=app_engine, enabled=True)
        read_loved_sync = runtime.listener._read_loved_sync
        changes = await read_loved_sync([importing_id, paused_id, unlinked_id, ghost_id])
        assert {change.user_id: change.state for change in changes} == {
            importing_id: "importing",
            paused_id: "paused",
        }
        assert len(changes) == 2
    finally:
        await _cleanup_loved_sync(owner_engine, [importing_id])
        await app_engine.dispose()


async def test_dos_avisos_del_mismo_usuario_dan_un_evento_solo_para_el(
    test_db_env: Settings, owner_engine, users  # noqa: F811
) -> None:
    owner_id = await _user(test_db_env, owner_engine, users)
    other_id = await _user(test_db_env, owner_engine, users)
    await _loved_sync_row(owner_engine, owner_id)
    await _loved_sync_row(owner_engine, other_id)

    registry = HubRegistry(reader=NoReads())
    subscribers = {user: Subscriber() for user in (owner_id, other_id)}
    for user, subscriber in subscribers.items():
        hub = registry._hubs.setdefault(user, UserHub(user, registry.reader))
        hub._subscribers.append(subscriber)

    app_engine = create_app_engine(test_db_env)
    runtime = build_realtime_runtime(settings=test_db_env, engine=app_engine, enabled=True)
    listener = RealtimeListener(
        connect=lambda: connect_with_app_role(test_db_env),
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        read_loved_sync=runtime.listener._read_loved_sync,
        on_loved_sync_changes=registry.notify_loved_sync_changes,
        loved_sync_batch_seconds=0.05,
    )
    task = asyncio.create_task(listener.run())
    try:
        await asyncio.sleep(1.0)  # el LISTEN ya está puesto (no hay señal pública de «escuchando»)
        await notify_loved_sync_changed(app_engine, owner_id)
        await notify_loved_sync_changed(app_engine, owner_id)
        await _eventually(lambda: subscribers[owner_id].events)
        await asyncio.sleep(0.5)  # margen para que un entregado de más llegara
        # Los dos avisos pueden caer en un mismo lote (un evento) o en dos (dos): lo que
        # importa es que todo vaya al dueño, con su estado, y nada al otro usuario.
        expected_event = HubEvent(LASTFM_LOVED_SYNC_CHANGED, {"state": "importing"})
        assert 1 <= len(subscribers[owner_id].events) <= 2
        assert all(event == expected_event for event in subscribers[owner_id].events)
        assert subscribers[other_id].events == []
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await registry.shutdown()
        await _cleanup_loved_sync(owner_engine, [owner_id, other_id])
        await app_engine.dispose()
