"""M22 T-b: el turno entero del envío de scrobbles contra PostgreSQL real, con Last.fm simulado.

`ScrobbleSender`, `ScrobbleOutboxStore`, la puerta y el cliente de Last.fm son los reales; el motor es el
del rol `melora_worker`, de modo que los permisos cuentan. Sólo el transporte HTTP es un doble
(`httpx.MockTransport`) con las formas medidas de `tests/unit/test_lastfm_scrobble_client.py`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text

import melora.lastfm.scrobble_outbox_store as outbox_module
from melora.data.engine import create_worker_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, OutboxState, RowPlan, next_utc_midnight
from melora.platform.config import LastFmCredentials, Settings
from melora.platform.field_encryption import FieldRef, encrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import LastFmClient
from melora.worker.scrobble_sender import ScrobbleSender
from tests.integration.pacer_support import make_pacer
from tests.integration.seed_playback import motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_WINDOW = timedelta(days=14)
_CREDENTIALS = LastFmCredentials(api_key="KEY-T-b", shared_secret="SECRET-T-b")
_SECRET_ARTIST = "ZZ-Artista-Reservado"
_SECRET_TRACK = "ZZ-Titulo-Reservado"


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
    yield created
    async with owner_engine.begin() as connection:
        for user_id in created:
            for table in ("scrobble_outbox", "lastfm_link"):
                await connection.execute(text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id})


@pytest.fixture
def keyring() -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: os.urandom(32)})


async def _user(
    settings: Settings, owner_engine, users: list[uuid.UUID], keyring: Keyring, *, sk: str | None = None,
    raw_cipher: bytes | None = None,
) -> tuple[uuid.UUID, str]:
    name = f"sender-t-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    users.append(user_id)
    session_key = sk or f"SK-{uuid.uuid4().hex[:12]}"
    if raw_cipher is None:
        cipher, version = encrypt_field(
            keyring,
            KeyPurpose.USER_SECRETS,
            FieldRef("lastfm_link", "session_key_ciphertext", str(user_id)),
            session_key.encode(),
        )
    else:
        cipher, version = raw_cipher, 1
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :n, :sk, :v, 'linked')"
            ),
            {"u": user_id, "n": f"lfm{uuid.uuid4().hex[:8]}", "sk": cipher, "v": version},
        )
    return user_id, session_key


def _base() -> datetime:
    return datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)


async def _rows(
    owner_engine,
    user_id: uuid.UUID,
    timestamps: list[datetime],
    *,
    state: str = "pending",
    claimed_at: datetime | None = None,
    artist: str = "Artista",
    track: str = "Pista",
) -> list[uuid.UUID]:
    ids = [uuid.uuid4() for _ in timestamps]
    params = [
        {
            "id": row_id, "u": user_id, "l": uuid.uuid4(), "ts": ts, "state": state, "claimed": claimed_at,
            "artist": artist, "track": track,
        }
        for row_id, ts in zip(ids, timestamps, strict=True)
    ]
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state, next_attempt_at, claimed_at) "
                "VALUES (:id, :u, :l, :artist, :track, 'Disco', 200, :ts, :state, "
                "now() - interval '1 minute', :claimed)"
            ),
            params,
        )
    return ids


async def _fetch(owner_engine, row_id: uuid.UUID):
    async with owner_engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM scrobble_outbox WHERE id = :i"), {"i": row_id})
        return result.mappings().one()


# --- Last.fm simulado -----------------------------------------------------------------------------


def _params(request: httpx.Request) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


def _sent_timestamps(params: dict[str, str]) -> list[str]:
    indexes = sorted(int(key[len("timestamp["):-1]) for key in params if key.startswith("timestamp["))
    return [params[f"timestamp[{index}]"] for index in indexes]


def _entry(timestamp: str, code: str = "0") -> dict[str, object]:
    return {
        "artist": {"corrected": "0", "#text": "x"},
        "album": {"corrected": "0"},
        "track": {"corrected": "0", "#text": "x"},
        "ignoredMessage": {"code": code, "#text": ""},
        "albumArtist": {"corrected": "0", "#text": ""},
        "timestamp": timestamp,
    }


def _scrobbles_body(codes_by_timestamp: list[tuple[str, str]]) -> dict[str, object]:
    accepted = sum(1 for _, code in codes_by_timestamp if code == "0")
    return {
        "scrobbles": {
            "@attr": {"accepted": accepted, "ignored": len(codes_by_timestamp) - accepted},
            "scrobble": [_entry(timestamp, code) for timestamp, code in codes_by_timestamp],
        }
    }


Responder = Callable[[dict[str, str]], httpx.Response]


def _accept_all(params: dict[str, str]) -> httpx.Response:
    return httpx.Response(200, json=_scrobbles_body([(ts, "0") for ts in _sent_timestamps(params)]))


def _error_body(code: int) -> Responder:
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
            params = _params(request)
            self.requests.append(params)
            return self.responder(params)

        http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
        self.store = ScrobbleOutboxStore(worker_engine)
        self.sender = ScrobbleSender(
            self.store,
            LastFmGate(PostgresGateStore(worker_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0),
            make_pacer(worker_engine),
            LastFmClient(_CREDENTIALS, http),
            lambda: keyring,
            window=_WINDOW,
            max_attempts=10,
            idle_seconds=0.0,
            jitter=lambda: 0.0,
        )

    def scrobble_requests(self) -> list[dict[str, str]]:
        return [params for params in self.requests if params["method"] == "track.scrobble"]


@pytest.fixture
def make_stack(worker_engine, keyring):
    def build(responder: Responder = _accept_all) -> Stack:
        return Stack(worker_engine, keyring, responder)

    return build


# --- 1. dos workers a la vez con más de 50 pending -------------------------------------------------


async def test_two_workers_with_more_than_fifty_pending_never_have_two_batches_in_flight(
    test_db_env, worker_engine, owner_engine, users, keyring, monkeypatch
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    base = _base()
    await _rows(owner_engine, user_id, [base + timedelta(seconds=2 * i) for i in range(120)])
    store = ScrobbleOutboxStore(worker_engine)

    original = outbox_module._select_batch
    first_selected = asyncio.Event()
    release_first = asyncio.Event()
    calls = 0

    async def gated(connection, selected_user):
        nonlocal calls
        calls += 1
        is_first = calls == 1
        rows = await original(connection, selected_user)
        if is_first:
            # El primer worker ya tiene bloqueadas 1-50 pero aún no ha confirmado: aquí entra el segundo.
            first_selected.set()
            await release_first.wait()
        return rows

    monkeypatch.setattr(outbox_module, "_select_batch", gated)

    first = asyncio.create_task(store.claim_batch(user_id, window=_WINDOW))
    await asyncio.wait_for(first_selected.wait(), timeout=10)
    second = await asyncio.wait_for(store.claim_batch(user_id, window=_WINDOW), timeout=10)
    release_first.set()
    first_batch = await asyncio.wait_for(first, timeout=10)

    claimed = sum(len(batch.rows) for batch in (first_batch, second) if batch is not None)
    async with owner_engine.connect() as connection:
        sending = (
            await connection.execute(
                text("SELECT count(*) FROM scrobble_outbox WHERE user_id = :u AND state = 'sending'"),
                {"u": user_id},
            )
        ).scalar_one()
    assert claimed == sending
    assert sending <= 50, f"{sending} filas en vuelo a la vez para un usuario"


# --- 2. B-2: nada lleva unconfirmed a pending ------------------------------------------------------


def _raising(error: Exception) -> Responder:
    def respond(params: dict[str, str]) -> httpx.Response:
        raise error

    return respond


def _signature_invalid_everywhere(params: dict[str, str]) -> httpx.Response:
    return httpx.Response(200, json={"error": 13, "message": "x"})


def _daily_limit(params: dict[str, str]) -> httpx.Response:
    return httpx.Response(200, json=_scrobbles_body([(ts, "5") for ts in _sent_timestamps(params)]))


def _ignored(params: dict[str, str]) -> httpx.Response:
    return httpx.Response(200, json=_scrobbles_body([(ts, "1") for ts in _sent_timestamps(params)]))


_B2_SCENARIOS: dict[str, Responder] = {
    "accepted": _accept_all,
    "ignored": _ignored,
    "daily_limit": _daily_limit,
    "error_11": _error_body(11),
    "error_16": _error_body(16),
    "error_9": _error_body(9),
    "error_4": _error_body(4),
    "error_29": _error_body(29),
    "error_26": _error_body(26),
    "error_10": _error_body(10),
    "error_13_probe_ok": _error_body(13),
    "error_13_probe_13": _signature_invalid_everywhere,
    "rejected_6": _error_body(6),
    "http_400": lambda params: httpx.Response(400, json={}),
    "http_503": lambda params: httpx.Response(503, text="x"),
    "not_sent": _raising(httpx.ConnectError("x")),
    "maybe_delivered": _raising(httpx.ReadTimeout("x")),
}


@pytest.mark.parametrize("scenario", list(_B2_SCENARIOS))
async def test_no_worker_path_moves_unconfirmed_back_to_pending(
    scenario, test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    stack = make_stack(_B2_SCENARIOS[scenario])
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    other_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    base = _base()
    old = await _rows(owner_engine, user_id, [base - timedelta(hours=1)], state="unconfirmed")
    pending = await _rows(owner_engine, user_id, [base + timedelta(seconds=2 * i) for i in range(2)])
    stale = await _rows(
        owner_engine, other_id, [base], state="sending", claimed_at=datetime.now(UTC) - timedelta(seconds=300)
    )

    for _ in range(3):
        await stack.sender.run_turn()

    for row_id in old + stale:
        row = await _fetch(owner_engine, row_id)
        assert row["state"] == "unconfirmed", f"{scenario}: {row['state']}"
        assert row["artist"] == "Artista"
    # Las que sí iban en el lote pueden acabar en cualquier estado, pero no hay más unconfirmed->pending:
    # las filas de este usuario que eran unconfirmed al empezar no aparecen entre las pending.
    async with owner_engine.connect() as connection:
        revived = (
            await connection.execute(
                text("SELECT count(*) FROM scrobble_outbox WHERE id = ANY(:ids) AND state = 'pending'"),
                {"ids": old + stale},
            )
        ).scalar_one()
    assert revived == 0
    assert len(pending) == 2


# --- 3. caída con sending ---------------------------------------------------------------------------


async def test_crash_with_sending_is_swept_to_unconfirmed_and_old_batch_touches_nothing(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    stack = make_stack()
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    other_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    base = _base()
    await _rows(owner_engine, user_id, [base + timedelta(seconds=2 * i) for i in range(3)])
    recent = await _rows(owner_engine, other_id, [base], state="sending", claimed_at=datetime.now(UTC))

    batch = await stack.store.claim_batch(user_id, window=_WINDOW)  # el worker "se cae" aquí
    assert batch is not None and len(batch.rows) == 3
    ids = [row.row_id for row in batch.rows]

    # Aún no han pasado 120 s: el barrido no las toca y el usuario no tiene turno.
    assert await stack.sender.run_turn() is False
    assert [(await _fetch(owner_engine, i))["state"] for i in ids] == ["sending"] * 3
    assert (await _fetch(owner_engine, recent[0]))["state"] == "sending"

    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE scrobble_outbox SET claimed_at = claimed_at - interval '300 seconds' WHERE id = ANY(:i)"),
            {"i": ids},
        )
    assert await stack.sender.run_turn() is False
    assert stack.requests == []
    for i in ids:
        row = await _fetch(owner_engine, i)
        assert row["state"] == "unconfirmed" and row["claimed_at"] is None and row["artist"] == "Artista"
    assert (await _fetch(owner_engine, recent[0]))["state"] == "sending"

    late = BatchPlan(rows=tuple(RowPlan(i, OutboxState.ACCEPTED, 0, ignored_code=0) for i in ids))
    assert await stack.store.apply_plan(user_id, batch.claim, late) == 0
    assert [(await _fetch(owner_engine, i))["state"] for i in ids] == ["unconfirmed"] * 3


# --- 4. turno de extremo a extremo -------------------------------------------------------------------


async def test_full_turn_decrypts_sk_signs_and_applies_measured_mixed_batch(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    base = _base()
    timestamps = [str(int(base.timestamp()) + offset) for offset in (0, 1, 2)]  # enviadas 3, 4, 5 de M5

    def measured(params: dict[str, str]) -> httpx.Response:
        sent = _sent_timestamps(params)
        assert sent == timestamps
        # Devueltas en orden 3, 5, 4: la ignorada (la del medio) al final.
        return httpx.Response(
            200, json=_scrobbles_body([(sent[0], "0"), (sent[2], "0"), (sent[1], "1")])
        )

    stack = make_stack(measured)
    user_id, session_key = await _user(test_db_env, owner_engine, users, keyring)
    ids = []
    for offset, artist in ((0, "Artista"), (1, "Unknown Artist"), (2, "Artista")):
        ids += await _rows(owner_engine, user_id, [base + timedelta(seconds=offset)], artist=artist)

    assert await stack.sender.run_turn() is True

    [request] = stack.scrobble_requests()
    assert request["sk"] == session_key
    assert request["api_sig"] and request["method"] == "track.scrobble"
    assert request["artist[1]"] == "Unknown Artist"
    states = [await _fetch(owner_engine, i) for i in ids]
    assert [row["state"] for row in states] == ["accepted", "ignored", "accepted"]
    assert states[1]["ignored_code"] == 1
    for row in states:
        assert row["artist"] is None and row["track"] is None and row["album"] is None
        assert row["resolved_at"] is not None and row["claimed_at"] is None


async def test_undecryptable_sk_sends_nothing_and_requeues_without_attempt(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    stack = make_stack()
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring, raw_cipher=b"no-es-un-cifrado-valido-0123456789")
    [row_id] = await _rows(owner_engine, user_id, [_base()])

    assert await stack.sender.run_turn() is False

    assert stack.requests == []
    row = await _fetch(owner_engine, row_id)
    assert row["state"] == "pending" and row["attempts"] == 0 and row["claimed_at"] is None
    assert datetime.now(UTC) + timedelta(seconds=30) < row["next_attempt_at"] < datetime.now(UTC) + timedelta(seconds=90)


# --- 5. ignored_code 5 -------------------------------------------------------------------------------


async def test_daily_limit_pauses_all_pending_until_midnight_and_others_keep_sending(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    limited_sk = f"SK-limited-{uuid.uuid4().hex[:8]}"

    def by_user(params: dict[str, str]) -> httpx.Response:
        return _daily_limit(params) if params.get("sk") == limited_sk else _accept_all(params)

    stack = make_stack(by_user)
    limited, _ = await _user(test_db_env, owner_engine, users, keyring, sk=limited_sk)
    healthy, healthy_sk = await _user(test_db_env, owner_engine, users, keyring)
    base = _base()
    limited_ids = await _rows(owner_engine, limited, [base + timedelta(seconds=2 * i) for i in range(3)])
    healthy_ids = await _rows(owner_engine, healthy, [base + timedelta(seconds=2 * i) for i in range(2)])

    for _ in range(4):
        await stack.sender.run_turn()

    midnight = next_utc_midnight(datetime.now(UTC))
    for row_id in limited_ids:
        row = await _fetch(owner_engine, row_id)
        assert row["state"] == "pending" and row["attempts"] == 0
        assert row["next_attempt_at"] == midnight
    for row_id in healthy_ids:
        assert (await _fetch(owner_engine, row_id))["state"] == "accepted"
    sks = [params["sk"] for params in stack.scrobble_requests()]
    assert sks.count(limited_sk) == 1 and sks.count(healthy_sk) == 1
    assert await stack.store.next_user_with_turn(None) != limited


# --- 6. equidad --------------------------------------------------------------------------------------


async def test_two_users_alternate_with_the_cursor(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack
):
    stack = make_stack()
    first, first_sk = await _user(test_db_env, owner_engine, users, keyring)
    second, second_sk = await _user(test_db_env, owner_engine, users, keyring)
    base = _base()
    # Dos escuchas en el mismo segundo no caben en un lote: cada turno envía una.
    for user_id in (first, second):
        await _rows(owner_engine, user_id, [base + timedelta(milliseconds=100), base + timedelta(milliseconds=700)])

    for _ in range(4):
        assert await stack.sender.run_turn() is True

    order = [params["sk"] for params in stack.scrobble_requests()]
    assert sorted(order) == sorted([first_sk, first_sk, second_sk, second_sk])
    assert order[0] != order[1] and order[1] != order[2] and order[2] != order[3]


# --- 7. nada sensible en el registro -----------------------------------------------------------------


async def test_logs_never_contain_sk_title_or_artist(
    test_db_env, worker_engine, owner_engine, users, keyring, make_stack, caplog
):
    caplog.set_level(logging.DEBUG)
    stack = make_stack(_error_body(11))
    user_id, session_key = await _user(test_db_env, owner_engine, users, keyring)
    broken_id, _ = await _user(test_db_env, owner_engine, users, keyring, raw_cipher=b"no-es-un-cifrado-valido-0123456789")
    base = _base()
    await _rows(
        owner_engine, user_id, [base, base + timedelta(seconds=2)], artist=_SECRET_ARTIST, track=_SECRET_TRACK
    )
    await _rows(owner_engine, broken_id, [base], artist=_SECRET_ARTIST, track=_SECRET_TRACK)

    for _ in range(3):
        await stack.sender.run_turn()

    assert stack.requests, "el escenario no llegó a enviar nada"
    lines = [f"{record.getMessage()} {record.exc_text or ''}" for record in caplog.records]
    assert lines, "el escenario no registró nada"
    for line in lines:
        assert session_key not in line
        assert _SECRET_ARTIST not in line and _SECRET_TRACK not in line
