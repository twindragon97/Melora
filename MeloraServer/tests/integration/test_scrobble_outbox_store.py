"""SQL del outbox de scrobbling (M22 S6b) contra PostgreSQL real, con el motor del worker.

Dos workers a la vez, caída con `sending` y B-2 son de `test-verifier`: aquí el núcleo del SQL.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from melora.data.engine import create_worker_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, DropReason, OutboxState, RowPlan
from melora.platform.config import Settings
from tests.integration.seed_playback import motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_WINDOW = timedelta(days=14)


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
                for table in ("scrobble_outbox", "lastfm_link"):
                    await connection.execute(text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id})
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


async def _user(settings: Settings, owner_engine, users: list[uuid.UUID], *, linked: bool = True) -> uuid.UUID:
    name = f"outbox-s6b-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    users.append(user_id)
    if linked:
        async with owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :n, :sk, 3, 'linked')"
                ),
                {"u": user_id, "n": f"lfm{uuid.uuid4().hex[:8]}", "sk": b"cifrado-de-prueba"},
            )
    return user_id


def _base() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)


async def _row(
    owner_engine,
    user_id: uuid.UUID,
    timestamp: datetime,
    *,
    state: str = "pending",
    next_attempt_at: datetime | None = None,
    claimed_at: datetime | None = None,
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state, next_attempt_at, claimed_at) "
                "VALUES (:id, :u, :l, 'Artista', 'Pista', 'Disco', 200, :ts, :state, "
                "COALESCE(:nxt, now() - interval '1 minute'), :claimed)"
            ),
            {
                "id": row_id, "u": user_id, "l": uuid.uuid4(), "ts": timestamp, "state": state,
                "nxt": next_attempt_at, "claimed": claimed_at,
            },
        )
    return row_id


async def _fetch(owner_engine, row_id: uuid.UUID):
    async with owner_engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM scrobble_outbox WHERE id = :i"), {"i": row_id})
        return result.mappings().one()


async def test_turn_requires_linked_user_without_sending_and_due_oldest(
    test_db_env, worker_engine, owner_engine, users
):
    store = ScrobbleOutboxStore(worker_engine)
    ready = await _user(test_db_env, owner_engine, users)
    busy = await _user(test_db_env, owner_engine, users)
    future = await _user(test_db_env, owner_engine, users)
    unlinked = await _user(test_db_env, owner_engine, users, linked=False)
    now = datetime.now(timezone.utc)
    base = _base()
    await _row(owner_engine, ready, base)
    await _row(owner_engine, busy, base)
    await _row(owner_engine, busy, base + timedelta(seconds=5), state="sending", claimed_at=now)
    await _row(owner_engine, future, base, next_attempt_at=now + timedelta(hours=1))
    await _row(owner_engine, unlinked, base)

    seen = set()
    cursor = None
    for _ in range(200):
        user_id = await store.next_user_with_turn(cursor)
        if user_id is None or user_id in seen:
            break
        seen.add(user_id)
        cursor = user_id

    assert ready in seen
    assert busy not in seen
    assert future not in seen
    assert unlinked not in seen


async def test_claim_closes_batch_at_second_collision(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    first = await _row(owner_engine, user_id, base + timedelta(milliseconds=100))
    colliding = await _row(owner_engine, user_id, base + timedelta(milliseconds=700))
    later = await _row(owner_engine, user_id, base + timedelta(seconds=3))

    batch = await store.claim_batch(user_id, window=_WINDOW)

    assert batch is not None
    assert [row.row_id for row in batch.rows] == [first]
    assert batch.rows[0].timestamp == str(int(base.timestamp()))
    assert batch.session_key_ciphertext == b"cifrado-de-prueba"
    assert batch.session_key_key_version == 3
    assert (await _fetch(owner_engine, first))["state"] == "sending"
    assert (await _fetch(owner_engine, colliding))["state"] == "pending"
    assert (await _fetch(owner_engine, later))["state"] == "pending"


async def test_claim_takes_distinct_seconds_in_order(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    ids = [await _row(owner_engine, user_id, base + timedelta(seconds=i * 2)) for i in range(3)]

    batch = await store.claim_batch(user_id, window=_WINDOW)

    assert batch is not None
    assert [row.row_id for row in batch.rows] == ids
    assert batch.claim is not None
    assert await store.claim_batch(user_id, window=_WINDOW) is None  # ya hay `sending`


async def test_future_next_attempt_closes_batch(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    first = await _row(owner_engine, user_id, base)
    waiting = await _row(
        owner_engine, user_id, base + timedelta(seconds=2),
        next_attempt_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    after = await _row(owner_engine, user_id, base + timedelta(seconds=4))

    batch = await store.claim_batch(user_id, window=_WINDOW)

    assert batch is not None
    assert [row.row_id for row in batch.rows] == [first]
    assert (await _fetch(owner_engine, waiting))["state"] == "pending"
    assert (await _fetch(owner_engine, after))["state"] == "pending"


async def test_claim_skips_locked_rows_without_waiting(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    locked = await _row(owner_engine, user_id, base)
    free = await _row(owner_engine, user_id, base + timedelta(seconds=2))

    async with owner_engine.begin() as holder:
        await holder.execute(text("SELECT 1 FROM scrobble_outbox WHERE id = :i FOR UPDATE"), {"i": locked})
        batch = await asyncio.wait_for(store.claim_batch(user_id, window=_WINDOW), timeout=10)

    assert batch is not None
    assert [row.row_id for row in batch.rows] == [free]


async def test_claim_drops_expired_pending_and_clears_names(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    old = await _row(owner_engine, user_id, datetime.now(timezone.utc) - timedelta(days=20))
    fresh = await _row(owner_engine, user_id, _base())

    batch = await store.claim_batch(user_id, window=_WINDOW)

    expired = await _fetch(owner_engine, old)
    assert expired["state"] == "dropped"
    assert expired["drop_reason"] == "expired"
    assert expired["resolved_at"] is not None
    assert expired["artist"] is None and expired["track"] is None
    assert batch is not None and [row.row_id for row in batch.rows] == [fresh]


async def test_apply_with_stale_claim_touches_nothing(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    row_id = await _row(owner_engine, user_id, _base())
    batch = await store.claim_batch(user_id, window=_WINDOW)
    assert batch is not None
    plan = BatchPlan(rows=(RowPlan(row_id, OutboxState.ACCEPTED, 0, ignored_code=0),))

    changed = await store.apply_plan(user_id, batch.claim - timedelta(seconds=30), plan)

    assert changed == 0
    row = await _fetch(owner_engine, row_id)
    assert row["state"] == "sending"
    assert row["artist"] == "Artista"


async def test_apply_terminal_clears_names_and_leaves_ignored_code_null_for_accepted(
    test_db_env, worker_engine, owner_engine, users
):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    base = _base()
    accepted = await _row(owner_engine, user_id, base)
    ignored = await _row(owner_engine, user_id, base + timedelta(seconds=2))
    dropped = await _row(owner_engine, user_id, base + timedelta(seconds=4))
    retried = await _row(owner_engine, user_id, base + timedelta(seconds=6))
    unconfirmed = await _row(owner_engine, user_id, base + timedelta(seconds=8))
    batch = await store.claim_batch(user_id, window=_WINDOW)
    assert batch is not None and len(batch.rows) == 5
    retry_at = datetime.now(timezone.utc) + timedelta(minutes=2)
    plan = BatchPlan(
        rows=(
            RowPlan(accepted, OutboxState.ACCEPTED, 0, ignored_code=0),
            RowPlan(ignored, OutboxState.IGNORED, 0, ignored_code=3),
            RowPlan(dropped, OutboxState.DROPPED, 10, drop_reason=DropReason.RETRIES_EXHAUSTED),
            RowPlan(retried, OutboxState.PENDING, 1, next_attempt_at=retry_at),
            RowPlan(unconfirmed, OutboxState.UNCONFIRMED, 0),
        )
    )
    announced: list[uuid.UUID] = []

    async def on_changed(changed_user: uuid.UUID) -> None:
        announced.append(changed_user)

    store = ScrobbleOutboxStore(worker_engine, on_changed=on_changed)
    assert await store.apply_plan(user_id, batch.claim, plan) == 5

    for row_id, state in ((accepted, "accepted"), (ignored, "ignored"), (dropped, "dropped")):
        row = await _fetch(owner_engine, row_id)
        assert row["state"] == state
        assert row["resolved_at"] is not None and row["claimed_at"] is None
        assert row["artist"] is None and row["track"] is None and row["album"] is None
        assert row["duration_s"] is None
    assert (await _fetch(owner_engine, accepted))["ignored_code"] is None
    assert (await _fetch(owner_engine, ignored))["ignored_code"] == 3
    assert (await _fetch(owner_engine, dropped))["drop_reason"] == "retries_exhausted"
    pending = await _fetch(owner_engine, retried)
    assert pending["state"] == "pending" and pending["attempts"] == 1 and pending["claimed_at"] is None
    assert pending["next_attempt_at"] == retry_at
    assert pending["artist"] == "Artista"
    waiting = await _fetch(owner_engine, unconfirmed)
    assert waiting["state"] == "unconfirmed" and waiting["artist"] == "Artista"
    assert announced == [user_id]


async def test_on_changed_failure_does_not_break_apply(test_db_env, worker_engine, owner_engine, users):
    user_id = await _user(test_db_env, owner_engine, users)
    row_id = await _row(owner_engine, user_id, _base())

    async def failing(_: uuid.UUID) -> None:
        raise RuntimeError("boom")

    store = ScrobbleOutboxStore(worker_engine, on_changed=failing)
    batch = await store.claim_batch(user_id, window=_WINDOW)
    assert batch is not None
    plan = BatchPlan(rows=(RowPlan(row_id, OutboxState.ACCEPTED, 0, ignored_code=0),))

    assert await store.apply_plan(user_id, batch.claim, plan) == 1
    assert (await _fetch(owner_engine, row_id))["state"] == "accepted"


async def test_daily_limit_pauses_every_pending_of_the_user(test_db_env, worker_engine, owner_engine, users):
    store = ScrobbleOutboxStore(worker_engine)
    user_id = await _user(test_db_env, owner_engine, users)
    other_user = await _user(test_db_env, owner_engine, users)
    base = _base()
    limited = await _row(owner_engine, user_id, base)
    bystander = await _row(
        owner_engine, user_id, base + timedelta(seconds=2), next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=1)
    )
    foreign = await _row(owner_engine, other_user, base)
    batch = await store.claim_batch(user_id, window=_WINDOW)
    assert batch is not None
    midnight = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    plan = BatchPlan(
        rows=(RowPlan(limited, OutboxState.PENDING, 0, next_attempt_at=midnight),),
        pause_pending_until=midnight,
    )
    foreign_before = (await _fetch(owner_engine, foreign))["next_attempt_at"]

    assert await store.apply_plan(user_id, batch.claim, plan) == 1

    assert (await _fetch(owner_engine, limited))["next_attempt_at"] == midnight
    assert (await _fetch(owner_engine, bystander))["next_attempt_at"] == midnight
    assert (await _fetch(owner_engine, foreign))["next_attempt_at"] == foreign_before


async def test_sweep_moves_only_stale_sending_to_unconfirmed(test_db_env, worker_engine, owner_engine, users):
    user_id = await _user(test_db_env, owner_engine, users)
    now = datetime.now(timezone.utc)
    base = _base()
    stale = await _row(owner_engine, user_id, base, state="sending", claimed_at=now - timedelta(seconds=300))
    recent = await _row(owner_engine, user_id, base + timedelta(seconds=2), state="sending", claimed_at=now)
    announced: list[uuid.UUID] = []

    async def on_changed(changed_user: uuid.UUID) -> None:
        announced.append(changed_user)

    store = ScrobbleOutboxStore(worker_engine, on_changed=on_changed)
    assert await store.sweep_stale_sending() >= 1

    swept = await _fetch(owner_engine, stale)
    assert swept["state"] == "unconfirmed" and swept["claimed_at"] is None
    assert (await _fetch(owner_engine, recent))["state"] == "sending"
    assert user_id in announced
