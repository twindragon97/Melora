"""El worker con «Last.fm requiere Pro» (error 33) contra PostgreSQL real, con Last.fm simulado.

Lector (`SignalReader`) y emisor (`ScrobbleSender`) son los reales, con el motor del rol `melora_worker`;
sólo el transporte HTTP es un doble. El 33 llega con la forma real: HTTP 403 y cuerpo
`{"error": 33, "message": "Pro Required - ..."}`.

Arnés del lector: `test_signal_turns`; arnés del emisor: `test_love_sender`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.love_enqueue import enqueue_love, enqueue_unlove
from tests.integration.test_love_sender import (  # noqa: F401 - fixtures y ayudantes del emisor
    _migrated,
    _queue,
    _queue_row,
    _sent_row,
    _track,
    _user,
    keyring,
    make_stack,
    owner_engine,
    users,
    worker_engine,
)
from tests.integration.test_scrobble_sender_t import _accept_all
from tests.integration.test_signal_turns import (  # noqa: F401 - `h` es una fixture
    Harness,
    h,
    only_due,
)

_PRO_BODY = {"error": 33, "message": "Pro Required - this feature requires a Last.fm Pro subscription"}
_RESET_PRO = text(
    "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = NULL WHERE id = 1"
)
_GATE_COLUMNS = text(
    "SELECT pro_required_since, pro_probe_due_at, love_reconcile_requested_at "
    "FROM lastfm_instance_state WHERE id = 1"
)


def _pro_required_response() -> httpx.Response:
    return httpx.Response(403, json=_PRO_BODY)


def _pro_required_everywhere(params: dict[str, str]) -> httpx.Response:
    return _pro_required_response()


def _pro_required_on_loves(params: dict[str, str]) -> httpx.Response:
    if params["method"] in ("track.love", "track.unlove"):
        return _pro_required_response()
    if params["method"] == "track.scrobble":
        return _accept_all(params)
    return httpx.Response(200, json={})


def _scrobbles_accepted(params: dict[str, str]) -> httpx.Response:
    if params["method"] == "track.scrobble":
        return _accept_all(params)
    return httpx.Response(200, json={})


@pytest.fixture(autouse=True)
async def _pro_state_clean(owner_engine, _migrated):
    """El aviso es estado de instancia: se deja sin él antes y después de cada prueba."""
    async with owner_engine.begin() as connection:
        await connection.execute(_RESET_PRO)
    yield
    async with owner_engine.begin() as connection:
        await connection.execute(_RESET_PRO)


async def _gate_columns(owner_engine):
    async with owner_engine.connect() as connection:
        return (await connection.execute(_GATE_COLUMNS)).one()


async def _outbox_row(owner_engine, user_id: uuid.UUID) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state, next_attempt_at) VALUES (:id, :u, :l, 'Artista', 'Pista', 'Disco', 200, "
                ":ts, 'pending', now() - interval '1 minute')"
            ),
            {"id": row_id, "u": user_id, "l": uuid.uuid4(), "ts": datetime.now(UTC) - timedelta(hours=1)},
        )
    return row_id


@pytest.fixture
async def outbox_cleanup(owner_engine, users):
    yield
    async with owner_engine.begin() as connection:
        for user_id in users[0]:
            await connection.execute(text("DELETE FROM scrobble_outbox WHERE user_id = :u"), {"u": user_id})


# --- 1. el lector: varias lecturas con 33 escriben el aviso una sola vez ------------------------------


async def test_varias_lecturas_con_33_escriben_el_aviso_una_vez_y_una_sola_linea(
    h: Harness, owner_engine, worker_engine, caplog: pytest.LogCaptureFixture
) -> None:
    first, second = await h.user(), await h.user()
    await only_due(h, first, "recent")
    await only_due(h, second, "recent")
    h.responder = _pro_required_everywhere
    caplog.set_level(logging.WARNING, logger="melora.lastfm.gate")

    # Los dos turnos pasan la puerta abierta antes de que ninguno la cierre: dos 33 llegan al registro.
    results = await asyncio.gather(h.reader().run_turn(), h.reader().run_turn())

    assert results == [True, True]
    assert h.methods() == ["user.getRecentTracks", "user.getRecentTracks"]  # no vacua: hubo dos lecturas
    row = await _gate_columns(owner_engine)
    assert row.pro_required_since is not None and row.pro_probe_due_at is not None
    detected = [r for r in caplog.records if "lastfm.pro_required.detected" in r.getMessage()]
    assert len(detected) == 1
    since = row.pro_required_since
    assert await PostgresGateStore(worker_engine).record_pro_required(3600.0) is False
    assert (await _gate_columns(owner_engine)).pro_required_since == since


# --- 3. el emisor: un love con 33 se queda pendiente y marca la puerta -----------------------------------


async def test_un_love_con_33_deja_la_fila_pendiente_y_marca_la_puerta(
    test_db_env, owner_engine, worker_engine, users, keyring, make_stack
) -> None:
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", artist="Ana", track="Uno")
    stack = make_stack(_pro_required_on_loves)

    assert await stack.sender.run_turn() is True

    [request] = stack.love_requests()
    assert request["method"] == "track.love"
    row = await _queue_row(owner_engine, user_id, track_id)
    assert row is not None and row["state"] == "pending" and row["action"] == "love"
    state = await PostgresGateStore(worker_engine).read_state()
    assert state.pro_required is True
    assert (await _gate_columns(owner_engine)).pro_required_since is not None
    # Retenido: el turno siguiente no vuelve a llamar por ese love.
    assert await stack.sender.run_turn() is False
    assert len(stack.love_requests()) == 1


# --- 2. el emisor: con el aviso puesto, el scrobble se envía y el now playing pasa -----------------------


async def test_con_el_aviso_el_scrobble_se_envia_y_el_now_playing_pasa(
    test_db_env, owner_engine, worker_engine, users, keyring, make_stack, outbox_cleanup
) -> None:
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    row_id = await _outbox_row(owner_engine, user_id)
    gate_store = PostgresGateStore(worker_engine)
    assert await gate_store.record_pro_required(3600.0) is True
    stack = make_stack(_scrobbles_accepted)

    assert await stack.sender.run_turn() is True

    assert [p["method"] for p in stack.requests] == ["track.scrobble"]
    async with owner_engine.connect() as connection:
        state = (
            await connection.execute(text("SELECT state FROM scrobble_outbox WHERE id = :i"), {"i": row_id})
        ).scalar_one()
    assert state == "accepted"
    gate_state = await gate_store.read_state()
    assert gate_state.pro_required is True
    assert gate_state.now_playing_allowed is True


# --- 5. la sonda con 200 limpia la puerta y el love retenido se envía --------------------------------------


async def test_una_sonda_con_200_limpia_la_puerta_renueva_la_cola_y_el_love_se_envia(
    h: Harness, test_db_env, owner_engine, worker_engine, users, keyring, make_stack
) -> None:
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    await _queue(owner_engine, user_id, track_id, "love", artist="Ana", track="Uno", created_ago=timedelta(days=2))
    gate_store = PostgresGateStore(worker_engine)
    assert await gate_store.record_pro_required(3600.0) is True
    async with owner_engine.begin() as connection:
        await connection.execute(text("UPDATE lastfm_instance_state SET pro_probe_due_at = now() WHERE id = 1"))
    h.responder = lambda params: httpx.Response(200, json={"toptags": {"tag": []}})
    stack = make_stack(_scrobbles_accepted)

    # Con el aviso puesto, el emisor no toca la cola de love.
    assert await stack.sender.run_turn() is False
    assert stack.requests == []

    assert await h.reader().run_turn() is False  # la sonda no lee a nadie: sólo comprueba

    assert h.methods() == ["artist.getTopTags"]
    columns = await _gate_columns(owner_engine)
    assert columns.pro_required_since is None and columns.pro_probe_due_at is None
    assert columns.love_reconcile_requested_at is not None
    async with owner_engine.connect() as connection:
        renewed = (
            await connection.execute(
                text(
                    "SELECT created_at > now() - interval '1 hour' AS fresh FROM lastfm_love_queue "
                    "WHERE user_id = :u AND track_id = :t"
                ),
                {"u": user_id, "t": track_id},
            )
        ).scalar_one()
    assert renewed is True  # estaba hace dos días

    assert await stack.sender.run_turn() is True

    [request] = stack.love_requests()
    assert request["method"] == "track.love" and request["artist"] == "Ana" and request["track"] == "Uno"
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is not None


# --- 6. like y unlike retenidos no llegan a Last.fm --------------------------------------------------------


async def test_like_y_unlike_retenidos_no_hacen_ninguna_llamada_al_limpiar(
    test_db_env, owner_engine, worker_engine, users, keyring, make_stack
) -> None:
    user_id = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _track(owner_engine, users)
    gate_store = PostgresGateStore(worker_engine)
    assert await gate_store.record_pro_required(3600.0) is True
    stack = make_stack(_pro_required_on_loves)
    async with owner_engine.begin() as connection:
        assert await enqueue_love(connection, user_id, track_id) is True
    async with owner_engine.begin() as connection:
        assert await enqueue_unlove(connection, user_id, track_id) is True

    assert await stack.sender.run_turn() is False  # retenido
    row = await _queue_row(owner_engine, user_id, track_id)
    assert row is not None and row["action"] == "unlove"

    assert await gate_store.clear_pro_required() is True
    assert await stack.sender.run_turn() is False  # el unlove sin rastro en `sent` se borra sin llamar

    assert stack.requests == []
    assert await _queue_row(owner_engine, user_id, track_id) is None
    assert await _sent_row(owner_engine, user_id, track_id) is None
