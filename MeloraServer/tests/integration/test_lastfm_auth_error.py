"""M22 S8a: el error 9 de Last.fm pasa el vínculo a `auth_error` (ADR-0034, R-1), contra PostgreSQL real.

Sender, store, puerta y cliente son los reales con el motor del rol `melora_worker`; sólo el transporte
HTTP es un doble. Reaprovecha la siembra de `test_scrobble_sender_t`.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

import httpx
from sqlalchemy import text

from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.providers.lastfm_client import LastFmClient
from melora.worker.scrobble_sender import ScrobbleSender
from tests.integration.pacer_support import make_pacer
from tests.integration.test_scrobble_sender_t import (  # noqa: F401 - fixtures de pytest
    _CREDENTIALS,
    _WINDOW,
    _accept_all,
    _base,
    _fetch,
    _migrated,
    _params,
    _rows,
    _user,
    keyring,
    owner_engine,
    users,
    worker_engine,
)


class Harness:
    def __init__(self, worker_engine, keyring, responder) -> None:
        self.requests: list[dict[str, str]] = []
        self.announced: list[tuple[uuid.UUID, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            params = _params(request)
            self.requests.append(params)
            return responder(params)

        async def announce(user_id: uuid.UUID, state: str) -> None:
            self.announced.append((user_id, state))

        self.store = ScrobbleOutboxStore(worker_engine)
        self.sender = ScrobbleSender(
            self.store,
            LastFmGate(PostgresGateStore(worker_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0),
            make_pacer(worker_engine),
            LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)),
            lambda: keyring,
            window=_WINDOW,
            max_attempts=10,
            idle_seconds=0.0,
            jitter=lambda: 0.0,
            on_link_changed=announce,
        )

    def sks(self) -> list[str]:
        return [p["sk"] for p in self.requests if p["method"] == "track.scrobble"]


def _error_for(bad_sk: str, code: int):
    def respond(params: dict[str, str]) -> httpx.Response:
        if params["method"] == "track.scrobble" and params.get("sk") == bad_sk:
            return httpx.Response(200, json={"error": code, "message": "x"})
        return _accept_all(params)

    return respond


async def _link_status(owner_engine, user_id: uuid.UUID) -> str:
    async with owner_engine.connect() as connection:
        return (
            await connection.execute(text("SELECT status FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()


async def test_error_9_marks_auth_error_once_stops_that_user_and_others_keep_sending(
    test_db_env, worker_engine, owner_engine, users, keyring, caplog
):
    caplog.set_level(logging.DEBUG)
    bad, bad_sk = await _user(test_db_env, owner_engine, users, keyring)
    good, good_sk = await _user(test_db_env, owner_engine, users, keyring)
    harness = Harness(worker_engine, keyring, _error_for(bad_sk, 9))
    base = _base()
    bad_ids = await _rows(owner_engine, bad, [base, base + timedelta(seconds=2)])
    good_ids = await _rows(owner_engine, good, [base, base + timedelta(seconds=2)])

    for _ in range(5):
        await harness.sender.run_turn()

    assert await _link_status(owner_engine, bad) == "auth_error"
    assert await _link_status(owner_engine, good) == "linked"
    for row_id in bad_ids:
        row = await _fetch(owner_engine, row_id)
        assert row["state"] == "pending" and row["attempts"] == 0 and row["claimed_at"] is None
    assert harness.sks().count(bad_sk) == 1  # sin más envíos de ese usuario
    assert harness.sks().count(good_sk) == 1
    for row_id in good_ids:
        assert (await _fetch(owner_engine, row_id))["state"] == "accepted"
    assert harness.announced == [(bad, "auth_error")]
    assert any(r.levelno >= logging.ERROR and "session_revoked" in r.getMessage() for r in caplog.records)
    assert all(bad_sk not in r.getMessage() for r in caplog.records)


async def test_error_9_of_an_in_flight_batch_does_not_mark_a_newer_link(
    test_db_env, worker_engine, owner_engine, users, keyring
):
    user_id, sk = await _user(test_db_env, owner_engine, users, keyring)
    harness = Harness(worker_engine, keyring, _error_for(sk, 9))
    [row_id] = await _rows(owner_engine, user_id, [_base()])

    original = harness.store.apply_plan

    async def relink_then_apply(uid, claim, plan):
        # El usuario revincula entre reclamar y aplicar: `linked_at` cambia.
        async with owner_engine.begin() as connection:
            await connection.execute(
                text("UPDATE lastfm_link SET linked_at = linked_at + interval '5 seconds' WHERE user_id = :u"),
                {"u": uid},
            )
        return await original(uid, claim, plan)

    harness.store.apply_plan = relink_then_apply  # type: ignore[method-assign]

    await harness.sender.run_turn()

    assert await _link_status(owner_engine, user_id) == "linked"
    assert harness.announced == []
    assert (await _fetch(owner_engine, row_id))["state"] == "pending"


async def test_error_4_does_not_mark_auth_error(test_db_env, worker_engine, owner_engine, users, keyring):
    user_id, sk = await _user(test_db_env, owner_engine, users, keyring)
    harness = Harness(worker_engine, keyring, _error_for(sk, 4))
    [row_id] = await _rows(owner_engine, user_id, [_base()])

    await harness.sender.run_turn()

    assert await _link_status(owner_engine, user_id) == "linked"
    assert harness.announced == []
    row = await _fetch(owner_engine, row_id)
    assert row["state"] == "pending" and row["attempts"] == 0
