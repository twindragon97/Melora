"""M22 S11b L-1/L-2: el worker envía loves y unloves contra PostgreSQL real, con Last.fm simulado.

`ScrobbleSender`, `LoveQueueStore`, la puerta y el cliente de Last.fm son los reales; el motor es el
del rol `melora_worker`. Sólo el transporte HTTP es un doble (`httpx.MockTransport`).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text

from melora.data.engine import create_worker_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.love_outcome import LoveFate, LovePlan
from melora.lastfm.love_queue_store import LoveQueueStore
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.platform.config import LastFmCredentials, Settings
from melora.platform.field_encryption import FieldRef, encrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import LastFmClient
from melora.worker.scrobble_sender import ScrobbleSender
from tests.integration.pacer_support import make_pacer
from tests.integration.seed_playback import insertar_pista, motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_WINDOW = timedelta(days=14)
_CREDENTIALS = LastFmCredentials(api_key="KEY-S11b", shared_secret="SECRET-S11b")


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _reset_gate(engine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, "
                "rate_limited_until = NULL, consecutive_rate_limits = 0 WHERE id = 1"
            )
        )


@pytest.fixture
async def owner_engine(test_db_env: Settings):
    engine = motor_propietario(test_db_env)
    await _reset_gate(engine)
    yield engine
    await _reset_gate(engine)
    await engine.dispose()


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_worker_engine(test_db_env)
    yield engine
    await engine.dispose()


@pytest.fixture
async def users(owner_engine):
    created: list[uuid.UUID] = []
    tracks: list[uuid.UUID] = []
    yield created, tracks
    async with owner_engine.begin() as connection:
        for user_id in created:
            for table in ("lastfm_love_queue", "lastfm_love_sent", "lastfm_link"):
                await connection.execute(text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id})
        for track_id in tracks:
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
                )
            ).scalar_one_or_none()
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            if artist is not None:
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})


@pytest.fixture
def keyring() -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: os.urandom(32)})


async def _user(settings: Settings, owner_engine, users, keyring: Keyring) -> uuid.UUID:
    name = f"love-s11b-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    users[0].append(user_id)
    cipher, version = encrypt_field(
        keyring,
        KeyPurpose.USER_SECRETS,
        FieldRef("lastfm_link", "session_key_ciphertext", str(user_id)),
        f"SK-{uuid.uuid4().hex[:12]}".encode(),
    )
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :n, :sk, :v, 'linked')"
            ),
            {"u": user_id, "n": f"lfm{uuid.uuid4().hex[:8]}", "sk": cipher, "v": version},
        )
    return user_id


async def _track(owner_engine, users) -> uuid.UUID:
    async with owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
    users[1].append(track_id)
    return track_id


async def _queue(
    owner_engine,
    user_id: uuid.UUID,
    track_id: uuid.UUID,
    action: str = "love",
    *,
    artist: str | None = "Artista",
    track: str | None = "Pista",
    attempts: int = 0,
    created_ago: timedelta = timedelta(minutes=5),
) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, attempts, "
                "next_attempt_at, created_at) VALUES (:u, :t, :a, :artist, :track, :attempts, "
                "now() - interval '1 minute', now() - make_interval(secs => :ago))"
            ),
            {
                "u": user_id, "t": track_id, "a": action, "artist": artist if action == "love" else None,
                "track": track if action == "love" else None, "attempts": attempts,
                "ago": created_ago.total_seconds(),
            },
        )


async def _sent(owner_engine, user_id: uuid.UUID, track_id: uuid.UUID, artist: str, track: str) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
                "VALUES (:u, :t, :artist, :track, now())"
            ),
            {"u": user_id, "t": track_id, "artist": artist, "track": track},
        )


async def _queue_row(owner_engine, user_id: uuid.UUID, track_id: uuid.UUID):
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT * FROM lastfm_love_queue WHERE user_id = :u AND track_id = :t"),
            {"u": user_id, "t": track_id},
        )
        return result.mappings().first()


async def _sent_row(owner_engine, user_id: uuid.UUID, track_id: uuid.UUID):
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT * FROM lastfm_love_sent WHERE user_id = :u AND track_id = :t"),
            {"u": user_id, "t": track_id},
        )
        return result.mappings().first()


# --- Last.fm simulado -----------------------------------------------------------------------------

Responder = Callable[[dict[str, str]], httpx.Response]


def _ok(params: dict[str, str]) -> httpx.Response:
    return httpx.Response(200, json={})


def _error(code: int) -> Responder:
    def respond(params: dict[str, str]) -> httpx.Response:
        if params["method"] == "auth.getToken":
            return httpx.Response(200, json={"token": "probe-token"})
        return httpx.Response(200, json={"error": code, "message": "x"})

    return respond


class Stack:
    def __init__(self, worker_engine, keyring: Keyring, responder: Responder) -> None:
        self.requests: list[dict[str, str]] = []
        self.responder = responder

        def handler(request: httpx.Request) -> httpx.Response:
            params = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
            self.requests.append(params)
            return self.responder(params)

        http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
        self.sender = ScrobbleSender(
            ScrobbleOutboxStore(worker_engine),
            LastFmGate(PostgresGateStore(worker_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0),
            make_pacer(worker_engine),
            LastFmClient(_CREDENTIALS, http),
            lambda: keyring,
            window=_WINDOW,
            max_attempts=10,
            idle_seconds=0.0,
            jitter=lambda: 0.0,
            love_store=LoveQueueStore(worker_engine),
        )

    def love_requests(self) -> list[dict[str, str]]:
        return [p for p in self.requests if p["method"] in ("track.love", "track.unlove")]


@pytest.fixture
def make_stack(worker_engine, keyring):
    def build(responder: Responder = _ok) -> Stack:
        return Stack(worker_engine, keyring, responder)

    return build


# --- L-1: la tabla de §6 ---------------------------------------------------------------------------


async def test_love_is_sent_clears_the_queue_and_leaves_sent(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", artist="Ana", track="Uno")
    stack = make_stack()

    assert await stack.sender.run_turn() is True  # un usuario sólo con loves tiene turno

    [request] = stack.love_requests()
    assert request["method"] == "track.love" and request["artist"] == "Ana" and request["track"] == "Uno"
    assert await _queue_row(owner_engine, user_id, track_id) is None
    sent = await _sent_row(owner_engine, user_id, track_id)
    assert sent["artist"] == "Ana" and sent["track"] == "Uno"


async def test_only_one_love_per_user_turn(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    first, second = await _track(owner_engine, users), await _track(owner_engine, users)
    await _queue(owner_engine, user_id, first)
    await _queue(owner_engine, user_id, second)
    stack = make_stack()

    await stack.sender.run_turn()

    assert len(stack.love_requests()) == 1
    remaining = [await _queue_row(owner_engine, user_id, t) for t in (first, second)]
    assert sum(row is not None for row in remaining) == 1


async def test_unlove_uses_the_names_stored_in_sent_and_clears_both(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _sent(owner_engine, user_id, track_id, "Nombre Viejo", "Titulo Viejo")
    await _queue(owner_engine, user_id, track_id, "unlove")
    stack = make_stack()

    await stack.sender.run_turn()

    [request] = stack.love_requests()
    assert request["method"] == "track.unlove"
    assert request["artist"] == "Nombre Viejo" and request["track"] == "Titulo Viejo"
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is None


async def test_unlove_without_sent_is_deleted_without_a_call(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "unlove")
    stack = make_stack()

    assert await stack.sender.run_turn() is False

    assert stack.requests == []
    assert await _queue_row(owner_engine, user_id, track_id) is None


async def test_like_then_unlike_before_sending_makes_no_call(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    async with owner_engine.begin() as connection:  # el unlike pisa la intención, como `enqueue_unlove`
        await connection.execute(
            text(
                "UPDATE lastfm_love_queue SET action = 'unlove', artist = NULL, track = NULL, "
                "version = version + 1 WHERE user_id = :u AND track_id = :t"
            ),
            {"u": user_id, "t": track_id},
        )
    stack = make_stack()

    await stack.sender.run_turn()

    assert stack.requests == []
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is None


async def test_version_change_during_the_call_leaves_the_row_pending(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    loop = asyncio.get_running_loop()

    async def bump() -> None:
        async with owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE lastfm_love_queue SET action = 'unlove', artist = NULL, track = NULL, "
                    "state = 'pending', claimed_at = NULL, version = version + 1 "
                    "WHERE user_id = :u AND track_id = :t"
                ),
                {"u": user_id, "t": track_id},
            )

    def responder(params: dict[str, str]) -> httpx.Response:
        asyncio.run_coroutine_threadsafe(bump(), loop).result(timeout=10)
        return httpx.Response(200, json={})

    stack = make_stack(responder)

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row is not None and row["state"] == "pending" and row["action"] == "unlove"
    assert row["version"] == 2


async def test_expired_window_drops_without_a_call(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", created_ago=timedelta(days=15))
    stack = make_stack()

    await stack.sender.run_turn()

    assert stack.requests == []
    assert await _queue_row(owner_engine, user_id, track_id) is None


async def test_closed_gate_makes_no_call(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'suspended' WHERE id = 1")
        )
    stack = make_stack()

    assert await stack.sender.run_turn() is False

    assert stack.requests == []
    assert (await _queue_row(owner_engine, user_id, track_id))["state"] == "pending"


# --- L-2: errores ----------------------------------------------------------------------------------


async def test_error_8_retries_with_an_attempt_and_keeps_sent(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(8))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 1 and row["claimed_at"] is None
    assert row["next_attempt_at"] > datetime.now(UTC)
    assert await _sent_row(owner_engine, user_id, track_id) is not None


async def test_maybe_delivered_retries_with_an_attempt(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")

    def timeout(params: dict[str, str]) -> httpx.Response:
        raise httpx.ReadTimeout("sin respuesta")

    stack = make_stack(timeout)

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 1


@pytest.mark.parametrize(("action", "sent_remains"), [("love", False), ("unlove", True)])
async def test_error_6_deletes_the_row_and_with_love_also_sent(
    test_db_env, owner_engine, users, keyring, make_stack, action, sent_remains
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, action)
    if action == "unlove":
        await _sent(owner_engine, user_id, track_id, "A", "T")
    stack = make_stack(_error(6))

    await stack.sender.run_turn()

    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert (await _sent_row(owner_engine, user_id, track_id) is not None) is sent_remains


async def test_tenth_attempt_deletes_the_row_and_sent_stays(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", attempts=9)
    stack = make_stack(_error(8))

    await stack.sender.run_turn()

    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is not None


async def test_error_9_requeues_without_attempt_and_marks_auth_error(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(9))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    async with owner_engine.connect() as connection:
        status = (
            await connection.execute(text("SELECT status FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    assert status == "auth_error"


async def test_error_26_requeues_without_attempt_and_stops_the_gate(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(26))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    async with owner_engine.connect() as connection:
        stopped = (
            await connection.execute(text("SELECT stopped_at FROM lastfm_instance_state WHERE id = 1"))
        ).scalar_one()
    assert stopped is not None


# --- T-d: barrido, ventana y los errores que faltaban ------------------------------------------------


async def _make_sending(owner_engine, user_id: uuid.UUID, track_id: uuid.UUID, *, claimed_ago_seconds: int) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE lastfm_love_queue SET state = 'sending', "
                "claimed_at = now() - make_interval(secs => :ago) WHERE user_id = :u AND track_id = :t"
            ),
            {"ago": claimed_ago_seconds, "u": user_id, "t": track_id},
        )


async def _gate_row(owner_engine):
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT stop_reason, rate_limited_until FROM lastfm_instance_state WHERE id = 1")
        )
        return result.mappings().one()


async def test_sweep_returns_a_stale_sending_row_to_pending_with_one_more_attempt(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", attempts=2)
    await _make_sending(owner_engine, user_id, track_id, claimed_ago_seconds=300)

    swept = await LoveQueueStore(worker_engine).sweep_stale_sending()

    assert swept >= 1
    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["claimed_at"] is None and row["attempts"] == 3


async def test_sweep_leaves_a_recent_sending_row_alone(test_db_env, owner_engine, worker_engine, users, keyring):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", attempts=2)
    await _make_sending(owner_engine, user_id, track_id, claimed_ago_seconds=10)

    await LoveQueueStore(worker_engine).sweep_stale_sending()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "sending" and row["claimed_at"] is not None and row["attempts"] == 2


async def test_sweep_keeps_the_version_so_a_late_response_still_matches(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    await _make_sending(owner_engine, user_id, track_id, claimed_ago_seconds=300)
    before = (await _queue_row(owner_engine, user_id, track_id))["version"]

    await LoveQueueStore(worker_engine).sweep_stale_sending()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["version"] == before and row["state"] == "pending"


async def test_expire_by_window_deletes_old_pending_and_counts_by_action(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    old_love = await _track(owner_engine, users)
    old_unlove = await _track(owner_engine, users)
    fresh = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, old_love, "love", created_ago=timedelta(days=14, minutes=1))
    await _queue(owner_engine, user_id, old_unlove, "unlove", created_ago=timedelta(days=20))
    await _queue(owner_engine, user_id, fresh, "love", created_ago=timedelta(days=13, hours=23))

    counts = await LoveQueueStore(worker_engine).expire_by_window(window=_WINDOW, batch_size=1000)

    assert counts.get("love", 0) >= 1 and counts.get("unlove", 0) >= 1
    assert await _queue_row(owner_engine, user_id, old_love) is None
    assert await _queue_row(owner_engine, user_id, old_unlove) is None
    assert await _queue_row(owner_engine, user_id, fresh) is not None


async def test_expire_by_window_does_not_touch_a_sending_row(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", created_ago=timedelta(days=30))
    await _make_sending(owner_engine, user_id, track_id, claimed_ago_seconds=5)

    await LoveQueueStore(worker_engine).expire_by_window(window=_WINDOW, batch_size=1000)

    assert (await _queue_row(owner_engine, user_id, track_id))["state"] == "sending"


async def test_window_expiry_is_logged_without_names(
    test_db_env, owner_engine, users, keyring, make_stack, caplog
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(
        owner_engine, user_id, track_id, "love", artist="NombreSecretoXyz", track="TituloSecretoXyz",
        created_ago=timedelta(days=15),
    )
    stack = make_stack()

    with caplog.at_level("INFO"):
        await stack.sender.run_turn()

    assert "love.expired" in caplog.text
    assert "NombreSecretoXyz" not in caplog.text and "TituloSecretoXyz" not in caplog.text


async def test_error_4_requeues_for_an_hour_without_attempt_or_auth_error(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(4))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert row["next_attempt_at"] > datetime.now(UTC) + timedelta(minutes=50)
    async with owner_engine.connect() as connection:
        status = (
            await connection.execute(text("SELECT status FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    assert status == "linked"


@pytest.mark.parametrize(("action", "sent_remains"), [("love", False), ("unlove", True)])
async def test_error_13_with_a_healthy_probe_rejects_and_with_love_clears_sent(
    test_db_env, owner_engine, users, keyring, make_stack, action, sent_remains
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, action)
    if action == "unlove":
        await _sent(owner_engine, user_id, track_id, "A", "T")
    stack = make_stack(_error(13))  # la sonda (auth.getToken) contesta bien

    await stack.sender.run_turn()

    assert [p["method"] for p in stack.requests].count("auth.getToken") == 1
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert (await _sent_row(owner_engine, user_id, track_id) is not None) is sent_remains
    assert (await _gate_row(owner_engine))["stop_reason"] is None


async def test_error_13_with_the_probe_also_failing_requeues_and_stops_the_gate(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(lambda params: httpx.Response(200, json={"error": 13, "message": "x"}))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert (await _gate_row(owner_engine))["stop_reason"] == "bad_signature"


async def test_error_13_with_an_inconclusive_probe_requeues_without_stopping(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")

    def respond(params: dict[str, str]) -> httpx.Response:
        code = 13 if params["method"] == "track.love" else 8
        return httpx.Response(200, json={"error": code, "message": "x"})

    stack = make_stack(respond)

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert (await _gate_row(owner_engine))["stop_reason"] is None


async def test_error_29_requeues_without_attempt_and_opens_the_breaker(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(29))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert (await _gate_row(owner_engine))["rate_limited_until"] is not None


async def test_error_10_requeues_without_attempt_and_stops_the_gate(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(_error(10))

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert (await _gate_row(owner_engine))["stop_reason"] == "invalid_key"


async def test_not_sent_requeues_without_attempt(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")

    def refuse(params: dict[str, str]) -> httpx.Response:
        raise httpx.ConnectError("sin ruta")

    stack = make_stack(refuse)

    await stack.sender.run_turn()

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert row["next_attempt_at"] > datetime.now(UTC)


async def test_http_400_rejects_and_with_love_clears_sent(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack(lambda params: httpx.Response(400, json={}))

    await stack.sender.run_turn()

    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is None


async def test_accepted_unlove_clears_sent(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _sent(owner_engine, user_id, track_id, "A", "T")
    await _queue(owner_engine, user_id, track_id, "unlove")
    stack = make_stack()

    await stack.sender.run_turn()

    assert len(stack.love_requests()) == 1
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is None


async def test_accepted_love_keeps_sent_and_clears_the_queue(test_db_env, owner_engine, users, keyring, make_stack):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    stack = make_stack()

    await stack.sender.run_turn()

    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is not None


async def test_decrypt_failure_requeues_without_attempt_and_makes_no_call(
    test_db_env, owner_engine, users, keyring, make_stack
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link SET session_key_ciphertext = :junk WHERE user_id = :u"),
            {"junk": os.urandom(48), "u": user_id},
        )
    stack = make_stack()

    await stack.sender.run_turn()

    assert stack.requests == []
    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 0
    assert row["next_attempt_at"] > datetime.now(UTC)


# --- Pregunta abierta: el barrido no aplica el tope de 10 intentos ----------------------------------


async def test_a_row_past_the_attempt_cap_that_keeps_hanging_is_eventually_expired_by_the_window(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", attempts=10, created_ago=timedelta(days=15))
    store = LoveQueueStore(worker_engine)
    await _make_sending(owner_engine, user_id, track_id, claimed_ago_seconds=300)

    await store.sweep_stale_sending()  # nada revienta: el contador pasa de 10 sin tope
    row = await _queue_row(owner_engine, user_id, track_id)
    assert row["state"] == "pending" and row["attempts"] == 11

    await store.expire_by_window(window=_WINDOW, batch_size=1000)
    assert await _queue_row(owner_engine, user_id, track_id) is None


async def test_late_response_does_not_delete_a_row_replaced_with_the_same_version(
    test_db_env, owner_engine, worker_engine, users, keyring
):
    # ABA: desvincular y revincular vacía la cola y la fila nueva nace también en la versión 1.
    # La respuesta tardía del reclamo anterior no debe borrarla (se distingue por `claimed_at`).
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love")
    store = LoveQueueStore(worker_engine)
    claimed = await store.claim_next(user_id, window=timedelta(hours=1))
    assert claimed is not None and claimed.version == 1

    async with owner_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM lastfm_love_queue WHERE user_id = :u AND track_id = :t"),
            {"u": user_id, "t": track_id},
        )
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, state, claimed_at) "
                "VALUES (:u, :t, 'love', 'Otra', 'Otra', 'sending', now() - interval '10 seconds')"
            ),
            {"u": user_id, "t": track_id},
        )

    for fate in (LoveFate.DELIVERED, LoveFate.REQUEUE):
        plan = LovePlan(fate, attempts=1, next_attempt_at=datetime.now(UTC) + timedelta(minutes=1))
        assert await store.apply_plan(claimed, plan) is False

    row = await _queue_row(owner_engine, user_id, track_id)
    assert row is not None and row["artist"] == "Otra" and row["state"] == "sending"
