"""M24c-4 S5c: el hub de cuentas de admin cableado en `HubRegistry`."""

from __future__ import annotations

import asyncio
import uuid

from melora.realtime.admin_account_hub import ADMIN_DOWNLOADS_ACCOUNT_CHANGED
from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.hub import DownloadsReading, HubEvent, HubRegistry

ADMIN_A = uuid.UUID(int=1)
ADMIN_B = uuid.UUID(int=2)
JOEL = uuid.UUID(int=21)
MARTA = uuid.UUID(int=22)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)

_real_sleep = asyncio.sleep


async def _settle() -> None:
    for _ in range(30):
        await _real_sleep(0)


class _FakeReader:
    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids) -> DownloadsReading:
        return DownloadsReading(
            version=1, rows={}, summary={}, bulks={}, live_bulk_ids=frozenset(), removed_row_states={}
        )

    async def read_versions(self, user_ids):
        return {user_id: 1 for user_id in user_ids}


class _Stream:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)

    def account_events(self) -> list[HubEvent]:
        return [event for event in self.events if event.type == ADMIN_DOWNLOADS_ACCOUNT_CHANGED]


async def _read(account_id: uuid.UUID) -> dict[str, object] | None:
    return {"account": {"user_id": str(account_id)}, "jobs": [], "generated_at": "t"}


def _registry() -> tuple[HubRegistry, AdminAccountInterest]:
    interest = AdminAccountInterest()
    registry = HubRegistry(
        reader=_FakeReader(),  # type: ignore[arg-type]
        admin_account_interest=interest,
        admin_account_read=_read,
    )
    return registry, interest


async def test_each_session_only_receives_the_account_it_watches() -> None:
    registry, interest = _registry()
    stream_a, stream_b = _Stream(), _Stream()
    await registry.subscribe(ADMIN_A, stream_a, session_id=SESSION_A)
    await registry.subscribe(ADMIN_B, stream_b, session_id=SESSION_B)
    interest.register(SESSION_A, ADMIN_A, JOEL)
    interest.register(SESSION_B, ADMIN_B, MARTA)

    registry.mark_admin_account_dirty()
    await _settle()

    assert [e.data["account"]["user_id"] for e in stream_a.account_events()] == [str(JOEL)]
    assert [e.data["account"]["user_id"] for e in stream_b.account_events()] == [str(MARTA)]
    await registry.shutdown()


async def test_a_stream_of_another_user_in_the_same_session_receives_nothing() -> None:
    registry, interest = _registry()
    stream_admin, stream_other = _Stream(), _Stream()
    await registry.subscribe(ADMIN_A, stream_admin, session_id=SESSION_A)
    await registry.subscribe(ADMIN_B, stream_other, session_id=SESSION_A)
    interest.register(SESSION_A, ADMIN_A, JOEL)

    registry.mark_admin_account_dirty()
    await _settle()

    assert len(stream_admin.account_events()) == 1
    assert stream_other.account_events() == []
    await registry.shutdown()


async def test_downloads_and_scheduler_notices_mark_the_account_hub() -> None:
    registry, interest = _registry()
    stream = _Stream()
    await registry.subscribe(ADMIN_A, stream, session_id=SESSION_A)
    interest.register(SESSION_A, ADMIN_A, JOEL)

    registry.notify_downloads_changed()
    await _settle()
    assert len(stream.account_events()) == 1

    interest.register(SESSION_B, ADMIN_A, MARTA)
    registry.mark_scheduler_state_dirty()
    await _real_sleep(0)
    await _settle()
    # SESSION_B no tiene stream: la lectura de MARTA ocurre pero no entrega a nadie.
    assert len(stream.account_events()) == 1
    await registry.shutdown()


async def test_shutdown_stops_the_account_hub_and_it_is_not_recreated() -> None:
    registry, interest = _registry()
    interest.register(SESSION_A, ADMIN_A, JOEL)
    registry.mark_admin_account_dirty()
    await _settle()
    task = registry._admin_account_hub._task  # type: ignore[union-attr]

    await registry.shutdown()
    registry.mark_admin_account_dirty()

    assert task.done()
    assert registry._admin_account_hub is None


async def test_without_a_reader_there_is_no_account_hub() -> None:
    interest = AdminAccountInterest()
    registry = HubRegistry(reader=_FakeReader(), admin_account_interest=interest)  # type: ignore[arg-type]
    interest.register(SESSION_A, ADMIN_A, JOEL)

    registry.mark_admin_account_dirty()
    await _settle()

    assert registry._admin_account_hub is None
    await registry.shutdown()
