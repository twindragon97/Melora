"""M22b E1: un turno real del SignalReader avisa por NOTIFY real tras leer loved (aunque no cambie ningún recuento).

Arnés y doble de Last.fm (httpx.MockTransport) son los de test_signal_turns; el LISTEN es real, como en
test_loved_sync_runner_users.
"""

from __future__ import annotations

import asyncio
import functools
import json

import httpx
from urllib.parse import parse_qs

from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL, notify_loved_sync_changed
from melora.lastfm.signal_store import LinkGuard
from melora.platform.config import Settings
from melora.providers.lastfm_client import LastFmClient
from melora.realtime.listener import connect_with_app_role
from melora.worker.signal_reader import SignalReader
from tests.integration.pacer_support import make_pacer
from tests.integration.test_signal_turns import (  # noqa: F401 - `h` es una fixture
    NOW,
    _CREDENTIALS,
    Harness,
    error_responder,
    h,
    only_due,
)

WAIT_SECONDS = 10.0


def _reader_with_notify(h: Harness) -> SignalReader:
    def handler(request: httpx.Request) -> httpx.Response:
        params = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        h.requests.append(params)
        return h.responder(params)

    client = LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler)))
    return SignalReader(
        h.turns,
        h.signals,
        h.gate,
        make_pacer(h.worker, h.pacer_clock),
        client,
        calls_per_turn=1,
        idle_seconds=0.0,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
        on_loved_read=functools.partial(notify_loved_sync_changed, h.worker),
    )


async def _notices_for_turn(h: Harness, test_db_env: Settings, signal: str, *, error_code: int | None) -> list[dict]:
    guard = await h.user()
    await only_due(h, guard, signal)
    if error_code is not None:
        h.responder = error_responder(error_code)
    payloads: list[str] = []
    listener = await connect_with_app_role(test_db_env)
    try:
        await listener.add_listener(LOVED_SYNC_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))
        await asyncio.sleep(1.0)  # el LISTEN ya está puesto (no hay señal pública de «escuchando»)
        assert await _reader_with_notify(h).run_turn() is True
        await asyncio.sleep(1.0)  # margen para que llegue el aviso (o para comprobar que no llega)
        return [p for p in map(json.loads, payloads) if p.get("user_id") == str(guard.user_id)]
    finally:
        await listener.close()


async def test_loved_incremental_leida_emite_un_aviso_real_aunque_no_cambie_nada(
    h: Harness, test_db_env: Settings
) -> None:
    notices = await _notices_for_turn(h, test_db_env, "loved_incremental", error_code=None)
    guard_id = h.user_ids[-1]
    assert h.methods() == ["user.getLovedTracks"]
    assert notices == [{"user_id": str(guard_id)}]


async def test_recent_leida_no_emite_aviso(h: Harness, test_db_env: Settings) -> None:
    notices = await _notices_for_turn(h, test_db_env, "recent", error_code=None)
    assert h.methods() == ["user.getRecentTracks"]
    assert notices == []


async def test_error_anotado_de_loved_incremental_emite_un_aviso(h: Harness, test_db_env: Settings) -> None:
    notices = await _notices_for_turn(h, test_db_env, "loved_incremental", error_code=6)
    guard_id = h.user_ids[-1]
    assert h.methods() == ["user.getLovedTracks"]
    assert (await h.sync(LinkGuard(guard_id, ""), "loved_incremental"))["last_outcome"] == "unknown_user"
    assert notices == [{"user_id": str(guard_id)}]
