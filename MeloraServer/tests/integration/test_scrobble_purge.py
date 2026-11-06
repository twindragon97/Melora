"""Purga del outbox de scrobbling (M22 S7, V-1) contra PostgreSQL real, con el motor del worker."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from melora.data.engine import create_worker_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.platform.config import Settings
from melora.worker.scrobble_purge import PURGE_BATCH_SIZE, ScrobblePurger
from tests.integration.seed_playback import motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_WINDOW = timedelta(days=14)
_RETENTION = timedelta(days=14)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def users(test_db_env: Settings):
    created: list[uuid.UUID] = []
    yield created
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            for user_id in created:
                await connection.execute(text("DELETE FROM scrobble_outbox WHERE user_id = :u"), {"u": user_id})
    finally:
        await engine.dispose()


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_worker_engine(test_db_env)
    yield engine
    await engine.dispose()


@pytest.fixture
async def owner_engine(test_db_env: Settings):
    engine = motor_propietario(test_db_env)
    yield engine
    await engine.dispose()


async def _user(settings: Settings, users: list[uuid.UUID]) -> uuid.UUID:
    name = f"purge-s7-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    users.append(user_id)
    return user_id


def _ago(**kwargs: float) -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(**kwargs)


async def _terminal(
    owner_engine, user_id: uuid.UUID, state: str, *, timestamp: datetime, resolved_ago: timedelta
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, timestamp_utc, state, ignored_code, "
                "drop_reason, resolved_at) VALUES (:id, :u, :l, :ts, :state, :code, :reason, now() - CAST(:ago AS interval))"
            ),
            {
                "id": row_id, "u": user_id, "l": uuid.uuid4(), "ts": timestamp, "state": state,
                "code": 2 if state == "ignored" else None,
                "reason": "rejected" if state == "dropped" else None,
                "ago": resolved_ago,
            },
        )
    return row_id


async def _live(owner_engine, user_id: uuid.UUID, state: str, *, timestamp: datetime) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state) VALUES (:id, :u, :l, 'Artista', 'Pista', 'Disco', 200, :ts, :state)"
            ),
            {"id": row_id, "u": user_id, "l": uuid.uuid4(), "ts": timestamp, "state": state},
        )
    return row_id


async def _remaining(owner_engine, user_id: uuid.UUID) -> set[uuid.UUID]:
    async with owner_engine.connect() as connection:
        result = await connection.execute(text("SELECT id FROM scrobble_outbox WHERE user_id = :u"), {"u": user_id})
        return {row[0] for row in result.all()}


async def _row(owner_engine, row_id: uuid.UUID):
    async with owner_engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM scrobble_outbox WHERE id = :i"), {"i": row_id})
        return result.mappings().one()


def _purger(worker_engine, listener=None) -> ScrobblePurger:
    store = ScrobbleOutboxStore(worker_engine, on_changed=listener)
    return ScrobblePurger(store, window=_WINDOW, retention=_RETENTION)


async def test_deletes_only_tombstones_older_than_retention(test_db_env, worker_engine, owner_engine, users):
    user_id = await _user(test_db_env, users)
    old_ignored = await _terminal(owner_engine, user_id, "ignored", timestamp=_ago(days=30), resolved_ago=timedelta(days=20))
    old_dropped = await _terminal(owner_engine, user_id, "dropped", timestamp=_ago(days=30), resolved_ago=timedelta(days=20))
    fresh_ignored = await _terminal(owner_engine, user_id, "ignored", timestamp=_ago(days=3), resolved_ago=timedelta(days=1))
    fresh_dropped = await _terminal(owner_engine, user_id, "dropped", timestamp=_ago(days=3), resolved_ago=timedelta(days=1))
    pending = await _live(owner_engine, user_id, "pending", timestamp=_ago(hours=1))

    await _purger(worker_engine).run_pass()

    assert await _remaining(owner_engine, user_id) == {fresh_ignored, fresh_dropped, pending}
    assert old_ignored not in await _remaining(owner_engine, user_id)
    assert old_dropped not in await _remaining(owner_engine, user_id)


async def test_keeps_the_three_latest_accepted_ranked_among_all_accepted(
    test_db_env, worker_engine, owner_engine, users
):
    user_id = await _user(test_db_env, users)
    old = timedelta(days=20)
    # Las 3 más recientes por escucha ya se resolvieron hace poco (no vencidas); la cuarta vence.
    # Si el rango se contara sólo entre las vencidas, esta cuarta sería la primera y se salvaría.
    newest = [
        await _terminal(owner_engine, user_id, "accepted", timestamp=_ago(hours=h), resolved_ago=timedelta(days=1))
        for h in (1, 2, 3)
    ]
    fourth = await _terminal(owner_engine, user_id, "accepted", timestamp=_ago(hours=4), resolved_ago=old)
    fifth = await _terminal(owner_engine, user_id, "accepted", timestamp=_ago(hours=5), resolved_ago=old)

    await _purger(worker_engine).run_pass()

    assert await _remaining(owner_engine, user_id) == set(newest)
    assert fourth not in await _remaining(owner_engine, user_id)
    assert fifth not in await _remaining(owner_engine, user_id)


async def test_keeps_three_accepted_per_user_when_all_are_old(test_db_env, worker_engine, owner_engine, users):
    user_a = await _user(test_db_env, users)
    user_b = await _user(test_db_env, users)
    kept: dict[uuid.UUID, list[uuid.UUID]] = {user_a: [], user_b: []}
    for user_id in (user_a, user_b):
        for hours in range(1, 6):
            row_id = await _terminal(
                owner_engine, user_id, "accepted", timestamp=_ago(days=20, hours=hours), resolved_ago=timedelta(days=19)
            )
            if hours <= 3:
                kept[user_id].append(row_id)

    await _purger(worker_engine).run_pass()

    assert await _remaining(owner_engine, user_a) == set(kept[user_a])
    assert await _remaining(owner_engine, user_b) == set(kept[user_b])


async def test_window_transitions_clear_names_and_never_revive_unconfirmed(
    test_db_env, worker_engine, owner_engine, users
):
    user_id = await _user(test_db_env, users)
    other_id = await _user(test_db_env, users)
    old_pending = await _live(owner_engine, user_id, "pending", timestamp=_ago(days=15))
    old_unconfirmed = await _live(owner_engine, user_id, "unconfirmed", timestamp=_ago(days=15))
    fresh_pending = await _live(owner_engine, user_id, "pending", timestamp=_ago(days=13))
    fresh_unconfirmed = await _live(owner_engine, user_id, "unconfirmed", timestamp=_ago(days=13))
    untouched_other = await _live(owner_engine, other_id, "pending", timestamp=_ago(days=1))
    announced: list[uuid.UUID] = []

    async def listener(announced_user: uuid.UUID) -> None:
        announced.append(announced_user)

    await _purger(worker_engine, listener).run_pass()

    expired = await _row(owner_engine, old_pending)
    assert (expired["state"], expired["drop_reason"]) == ("dropped", "expired")
    stale = await _row(owner_engine, old_unconfirmed)
    assert (stale["state"], stale["drop_reason"]) == ("dropped", "unconfirmed_expired")
    for row in (expired, stale):
        assert row["resolved_at"] is not None
        assert (row["artist"], row["track"], row["album"], row["duration_s"]) == (None, None, None, None)
    assert (await _row(owner_engine, fresh_pending))["state"] == "pending"
    assert (await _row(owner_engine, fresh_unconfirmed))["state"] == "unconfirmed"
    assert (await _row(owner_engine, untouched_other))["state"] == "pending"
    assert announced.count(user_id) == 1
    assert other_id not in announced


async def test_deleting_does_not_announce(test_db_env, worker_engine, owner_engine, users):
    user_id = await _user(test_db_env, users)
    await _terminal(owner_engine, user_id, "ignored", timestamp=_ago(days=30), resolved_ago=timedelta(days=20))
    announced: list[uuid.UUID] = []

    async def listener(announced_user: uuid.UUID) -> None:
        announced.append(announced_user)

    await _purger(worker_engine, listener).run_pass()

    assert user_id not in announced


async def test_batches_of_500_take_two_passes_and_the_purge_is_idempotent(
    test_db_env, worker_engine, owner_engine, users
):
    user_id = await _user(test_db_env, users)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, timestamp_utc, state, ignored_code, resolved_at) "
                "SELECT gen_random_uuid(), :u, gen_random_uuid(), now() - interval '40 days' - n * interval '1 second', "
                "'ignored', 2, now() - interval '20 days' FROM generate_series(1, 700) AS n"
            ),
            {"u": user_id},
        )
    store = ScrobbleOutboxStore(worker_engine)

    first = await store.delete_old_terminals(retention=_RETENTION, keep_accepted=3, batch_size=PURGE_BATCH_SIZE)
    assert sum(first.values()) == 500
    assert len(await _remaining(owner_engine, user_id)) == 200

    assert await _purger(worker_engine).run_pass() is True
    assert await _remaining(owner_engine, user_id) == set()
    assert await _purger(worker_engine).run_pass() is False
