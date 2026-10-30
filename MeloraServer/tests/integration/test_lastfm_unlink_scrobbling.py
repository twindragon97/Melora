"""M22 S9 (D-1): desvincular borra los datos de scrobbling del usuario, y sólo los suyos.

Usa el rol `melora_app` (el de la API) y, para el lote en vuelo, el del worker. El encolado concurrente se
ejercita con el `ScrobbleEnqueuer` real: es su `FOR SHARE` lo que `unlink` debe esperar (DM-15).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine, create_worker_engine
from melora.lastfm.link_store import LastFmLinkStore
from melora.lastfm.scrobble_enqueue import ScrobbleEnqueuer
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, OutboxState, RowPlan
from melora.playback.models import IncomingListen, ListenOutcome, ListenStatus
from tests.integration.test_lastfm_relink import (  # noqa: F401
    _seed_love,
    _seed_outbox,
    _seed_pending_only,
    track_id,
)
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401

_WINDOW_DAYS = 14
_TABLES = ("scrobble_outbox", "lastfm_love_queue", "lastfm_love_sent")


@pytest.fixture
async def store(stack: Stack):
    engine = create_app_engine(stack.settings)
    yield LastFmLinkStore(engine)
    await engine.dispose()


async def _rows_of(stack: Stack, user_id: uuid.UUID) -> dict[str, int]:
    return {
        table: await stack.count(f"SELECT count(*) FROM {table} WHERE user_id = :u", u=user_id)
        for table in _TABLES
    }


async def _enqueue_one(connection, user_id: uuid.UUID, track: uuid.UUID) -> bool:
    now = datetime.now(timezone.utc)
    listen = IncomingListen(
        client_listen_id=uuid.uuid4(),
        track_id=track,
        started_at=now + timedelta(minutes=1),  # posterior a `linked_at`, que nace con `now()` de la base
        played_ms=0,
        duration_ms=200_000,
        context_kind="other",
    )
    outcome = ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=uuid.uuid4())
    return await ScrobbleEnqueuer(connection, user_id, now, _WINDOW_DAYS).enqueue(listen, outcome)


async def test_desvincular_borra_todo_lo_del_usuario_y_nada_de_otro(
    stack: Stack, store: LastFmLinkStore, track_id: uuid.UUID, caplog: pytest.LogCaptureFixture
) -> None:
    user_id, _ = await stack.login()
    other_id, _ = await stack.login()
    for owner in (user_id, other_id):
        await stack.seed_link(owner, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
        await _seed_outbox(stack, owner)
        await _seed_love(stack, owner, track_id)
    undelivered = await stack.count(
        "SELECT count(*) FROM scrobble_outbox WHERE user_id = :u "
        "AND state IN ('pending', 'sending', 'unconfirmed')",
        u=user_id,
    )
    assert undelivered == 3

    with caplog.at_level(logging.INFO, logger="melora.lastfm.link_store"):
        assert await store.unlink(user_id, None) is True

    assert await _rows_of(stack, user_id) == dict.fromkeys(_TABLES, 0)
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0
    assert await _rows_of(stack, other_id) == {
        "scrobble_outbox": 5,
        "lastfm_love_queue": 1,
        "lastfm_love_sent": 1,
    }
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=other_id) == 1
    (message,) = [r.getMessage() for r in caplog.records if "lastfm.unlink.data_deleted" in r.getMessage()]
    assert f"undelivered={undelivered} outbox=5 loves_queued=1 loves_sent=1" in message
    assert "Artista" not in message and "Pista" not in message


async def test_sin_vinculo_desvincular_no_hace_nada(stack: Stack, store: LastFmLinkStore) -> None:
    user_id, _ = await stack.login()
    assert await store.unlink(user_id, None) is False


async def test_un_lote_en_vuelo_aplica_cero_filas_y_no_reinserta(stack: Stack, store: LastFmLinkStore) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "linked")
    await _seed_pending_only(stack, user_id)
    worker_engine = create_worker_engine(stack.settings)
    try:
        outbox = ScrobbleOutboxStore(worker_engine)
        batch = await outbox.claim_batch(user_id, window=timedelta(days=14))
        assert batch is not None and len(batch.rows) == 1

        assert await store.unlink(user_id, None) is True

        plan = BatchPlan(
            rows=tuple(RowPlan(row.row_id, OutboxState.ACCEPTED, row.attempts + 1) for row in batch.rows)
        )
        assert await outbox.apply_plan(user_id, batch.claim, plan) == 0
    finally:
        await worker_engine.dispose()
    assert (await _rows_of(stack, user_id))["scrobble_outbox"] == 0


async def test_desvincular_espera_al_encolado_abierto_y_se_lleva_lo_que_encola(
    stack: Stack, store: LastFmLinkStore, track_id: uuid.UUID
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "linked")
    engine = create_app_engine(stack.settings)
    holder = await engine.connect()
    transaction = await holder.begin()
    unlinker: asyncio.Task | None = None
    try:
        assert await _enqueue_one(holder, user_id, track_id) is True  # toma el `FOR SHARE` del vínculo
        unlinker = asyncio.create_task(store.unlink(user_id, None))
        done, _ = await asyncio.wait({unlinker}, timeout=1.5)
        assert not done, "desvincular no esperó al COMMIT del encolado"
        assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 1
        await transaction.commit()
        assert await asyncio.wait_for(unlinker, timeout=10) is True
    finally:
        if transaction.is_active:
            await transaction.rollback()
        await holder.close()
        if unlinker is not None and not unlinker.done():
            unlinker.cancel()
            await asyncio.gather(unlinker, return_exceptions=True)
        await engine.dispose()
    # La fila que el encolado confirmó antes del `unlink` no sobrevive al `unlink`.
    assert await _rows_of(stack, user_id) == dict.fromkeys(_TABLES, 0)


async def test_una_escucha_posterior_al_commit_de_desvincular_no_encola(
    stack: Stack, store: LastFmLinkStore, track_id: uuid.UUID
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "linked")
    assert await store.unlink(user_id, None) is True

    engine = create_app_engine(stack.settings)
    try:
        async with engine.begin() as connection:
            assert await _enqueue_one(connection, user_id, track_id) is False
    finally:
        await engine.dispose()
    assert (await _rows_of(stack, user_id))["scrobble_outbox"] == 0
