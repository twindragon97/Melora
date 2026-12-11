"""`POST /api/v1/admin/providers/{id}/test` contra `melora_ci`.

La peticion va por la app real (rol `melora_app`): si faltara un permiso de lectura sobre el freno o la puerta,
o de escritura sobre `lastfm_instance_state`, la ruta daria 503 o la puerta no cambiaria. Sin red real: el
cliente HTTP de Last.fm es un `httpx.MockTransport` y la sonda de YouTube Music es un registrador.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

import httpx
import pytest
from sqlalchemy import text

from melora.interfaces.http.provider_probes import OK
from melora.platform.config import LastFmCredentials
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)
from tests.integration.test_scheduler_claim import _RESET_STATE_SQL

_RESET_LASTFM_SQL = (
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, rate_limited_until = NULL, "
    "consecutive_rate_limits = 0 WHERE id = 1"
)
_TOKEN = "TOKEN-SECRETO-4471"


def _path(provider_id: str) -> str:
    return f"/api/v1/admin/providers/{provider_id}/test"


class _Stubs:
    """Lo que contestara Last.fm y lo que se llamo."""

    def __init__(self) -> None:
        self.lastfm_body: dict = {"token": _TOKEN}
        self.lastfm_calls = 0
        self.lastfm_methods: list[str | None] = []
        self.youtube_calls = 0


@pytest.fixture(autouse=True)
async def stubs(env: _Env, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Stubs]:  # noqa: F811
    state = _Stubs()

    def handler(request: httpx.Request) -> httpx.Response:
        state.lastfm_calls += 1
        params = dict(request.url.params) | dict(parse_qsl(request.content.decode()))
        state.lastfm_methods.append(params.get("method"))
        return httpx.Response(200 if "token" in state.lastfm_body else 400, json=state.lastfm_body)

    async def youtube_probe(_factory):
        state.youtube_calls += 1
        return OK

    monkeypatch.setattr(
        "melora.interfaces.http.app.build_lastfm_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(
        "melora.interfaces.http.app.load_lastfm_credentials", lambda: LastFmCredentials("key", "secret")
    )
    monkeypatch.setattr("melora.interfaces.http.app.probe_youtube_music", youtube_probe)

    async def reset() -> None:
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(_RESET_STATE_SQL))
            await connection.execute(text(_RESET_LASTFM_SQL))

    await reset()
    yield state
    await reset()


async def _post(env: _Env, client: httpx.AsyncClient, provider_id: str) -> httpx.Response:  # noqa: F811
    admin = await _account(env, "admin")
    return await client.post(_path(provider_id), headers=admin.headers)


async def _gate(env: _Env) -> tuple:
    async with env.owner_engine.begin() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT stop_reason, stopped_at, rate_limited_until, consecutive_rate_limits "
                    "FROM lastfm_instance_state WHERE id = 1"
                )
            )
        ).one()
    return tuple(row)


async def test_youtube_with_active_brake_is_not_run_and_probe_is_not_called(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE acquisition_scheduler SET brake_level = 1, brake_until = :u, "
                "brake_reason = 'rate_limited' WHERE id = 1"
            ),
            {"u": datetime.now(timezone.utc) + timedelta(hours=1)},
        )

    response = await _post(env, client, "youtube_music")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["provider"], body["result"], body["reason"]) == ("youtube_music", "not_run", "brake_active")
    assert body["latency_ms"] is None
    assert stubs.youtube_calls == 0


async def test_youtube_without_brake_calls_probe(env: _Env, client: httpx.AsyncClient, stubs: _Stubs) -> None:  # noqa: F811
    response = await _post(env, client, "youtube_music")

    assert response.status_code == 200, response.text
    assert response.json()["result"] == "ok"
    assert stubs.youtube_calls == 1


async def test_lastfm_error_10_fails_and_stops_the_gate(env: _Env, client: httpx.AsyncClient, stubs: _Stubs) -> None:  # noqa: F811
    stubs.lastfm_body = {"error": 10, "message": "Invalid API key"}

    response = await _post(env, client, "lastfm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["result"], body["reason"]) == ("failed", "invalid_key")
    stop_reason, stopped_at, rate_limited_until, consecutive = await _gate(env)
    assert stop_reason == "invalid_key"
    assert stopped_at is not None
    assert rate_limited_until is None
    assert consecutive == 0


async def test_lastfm_error_29_fails_and_opens_the_breaker_only(env: _Env, client: httpx.AsyncClient, stubs: _Stubs) -> None:  # noqa: F811
    stubs.lastfm_body = {"error": 29, "message": "Rate limit exceeded"}

    response = await _post(env, client, "lastfm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["result"], body["reason"]) == ("failed", "rate_limited")
    stop_reason, stopped_at, rate_limited_until, consecutive = await _gate(env)
    assert stop_reason is None and stopped_at is None
    assert rate_limited_until is not None
    assert consecutive == 1


async def test_lastfm_success_changes_nothing_and_does_not_leak_the_token(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    response = await _post(env, client, "lastfm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["result"], body["reason"]) == ("ok", None)
    assert set(body) == {"provider", "result", "reason", "latency_ms", "checked_at"}
    assert _TOKEN not in response.text
    assert await _gate(env) == (None, None, None, 0)
    # `auth.getToken` y la lectura fija que distingue una clave sin Pro.
    assert stubs.lastfm_methods == ["auth.getToken", "artist.getTopTags"]


async def test_lastfm_with_current_stop_is_not_run_and_does_not_consume_the_window(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'invalid_key' WHERE id = 1")
        )
    admin = await _account(env, "admin")

    first = await client.post(_path("lastfm"), headers=admin.headers)
    second = await client.post(_path("lastfm"), headers=admin.headers)

    for response in (first, second):
        assert response.status_code == 200, response.text
        assert (response.json()["result"], response.json()["reason"]) == ("not_run", "stopped")
    assert stubs.lastfm_calls == 0


async def test_second_test_of_same_provider_within_60s_is_429_with_retry_after(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    admin = await _account(env, "admin")

    first = await client.post(_path("lastfm"), headers=admin.headers)
    second = await client.post(_path("lastfm"), headers=admin.headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
    assert 1 <= int(second.headers["retry-after"]) <= 60
    # Las dos llamadas del primer Test; el segundo no llega a llamar.
    assert stubs.lastfm_methods == ["auth.getToken", "artist.getTopTags"]


async def test_listener_gets_403(env: _Env, client: httpx.AsyncClient, stubs: _Stubs) -> None:  # noqa: F811
    listener = await _account(env, "listener")

    response = await client.post(_path("lastfm"), headers=listener.headers)

    assert response.status_code == 403, response.text
    assert stubs.lastfm_calls == 0


async def test_response_is_no_store(env: _Env, client: httpx.AsyncClient) -> None:  # noqa: F811
    response = await _post(env, client, "lastfm")

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
