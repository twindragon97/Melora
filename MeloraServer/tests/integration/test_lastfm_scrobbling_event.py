"""M22 S13 de extremo a extremo: `ScrobbleOutboxStore.apply_plan` real -> NOTIFY real
`melora_lastfm_scrobbling` -> `RealtimeListener` con LISTEN real -> `HubRegistry` -> sólo el dueño.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta

from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, OutboxState, RowPlan
from melora.lastfm.scrobbling_notify import SCROBBLING_CHANNEL, build_scrobbling_announcer
from melora.platform.config import Settings
from melora.realtime.hub import LASTFM_SCROBBLING_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import RealtimeListener, connect_with_app_role
from tests.integration.test_scrobble_outbox_store import (  # noqa: F401
    _base,
    _migrated,
    _row,
    _user,
    owner_engine,
    users,
    worker_engine,
)

TIMEOUT = 5.0
WINDOW = timedelta(days=14)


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


async def test_apply_plan_real_emite_un_solo_evento_y_solo_al_dueno(
    test_db_env: Settings, worker_engine, owner_engine, users  # noqa: F811
) -> None:
    owner_id = await _user(test_db_env, owner_engine, users)
    other_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    first = await _row(owner_engine, owner_id, base)
    second = await _row(owner_engine, owner_id, base + timedelta(seconds=5))

    registry = HubRegistry(reader=NoReads())
    subscribers = {user: Subscriber() for user in (owner_id, other_id)}
    for user, subscriber in subscribers.items():
        hub = registry._hubs.setdefault(user, UserHub(user, registry.reader))
        hub._subscribers.append(subscriber)

    app_engine = create_app_engine(test_db_env)

    async def read_existing_users(user_ids):
        async with app_engine.connect() as connection:
            result = await connection.execute(
                text("SELECT id FROM app_user WHERE id = ANY(CAST(:user_ids AS uuid[]))"),
                {"user_ids": [str(user_id) for user_id in user_ids]},
            )
            return [row[0] for row in result]

    listener = RealtimeListener(
        connect=lambda: connect_with_app_role(test_db_env),
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        read_existing_users=read_existing_users,
        on_scrobbling_changes=registry.notify_scrobbling_changes,
        scrobbling_batch_seconds=0.05,
    )
    task = asyncio.create_task(listener.run())
    payloads: list[str] = []
    raw_listener = await connect_with_app_role(test_db_env)
    try:
        await raw_listener.add_listener(SCROBBLING_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))
        await asyncio.sleep(1.0)  # el LISTEN ya está puesto (no hay señal pública de «escuchando»)
        store = ScrobbleOutboxStore(worker_engine, on_changed=build_scrobbling_announcer(worker_engine))
        batch = await store.claim_batch(owner_id, window=WINDOW)
        assert batch is not None and len(batch.rows) == 2
        plan = BatchPlan(
            rows=(
                RowPlan(first, OutboxState.ACCEPTED, 0, ignored_code=0),
                RowPlan(second, OutboxState.ACCEPTED, 0, ignored_code=0),
            )
        )
        assert await store.apply_plan(owner_id, batch.claim, plan) == 2

        await _eventually(lambda: subscribers[owner_id].events)
        await asyncio.sleep(0.5)  # margen para que un entregado de más llegara
        assert subscribers[owner_id].events == [HubEvent(LASTFM_SCROBBLING_CHANGED, {})]
        assert subscribers[other_id].events == []
        # Dos filas aplicadas, un solo NOTIFY, y con la carga mínima.
        assert [json.loads(payload) for payload in payloads] == [{"user_id": str(owner_id)}]
    finally:
        await raw_listener.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await registry.shutdown()
        await app_engine.dispose()
