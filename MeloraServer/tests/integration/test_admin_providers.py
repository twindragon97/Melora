"""`GET /api/v1/admin/providers` contra `melora_ci`.

La peticion va por la app real (rol `melora_app`): si la migracion 0069 no le diera `SELECT` sobre las
columnas que lee el lector, la ruta daria 503. Se siembra con el rol propietario.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.interfaces.http.provider_probes import probe_listenbrainz
from melora.platform.config import ListenBrainzToken
from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import ListenBrainzAdapter
from tests.integration.seed_playback import insertar_asset, insertar_pista, vaciar_catalogo
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)
from tests.integration.test_scheduler_claim import _RESET_STATE_SQL

_PATH = "/api/v1/admin/providers"
_RESET_LASTFM_SQL = (
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, rate_limited_until = NULL, "
    "consecutive_rate_limits = 0, pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1"
)
_REASON_MARK = "SECRETO-failure-reason-7731"
_NOW = datetime.now(timezone.utc)


def _ago(minutes: int) -> datetime:
    return _NOW - timedelta(minutes=minutes)


@pytest.fixture(autouse=True)
async def _clean(env: _Env) -> AsyncIterator[None]:
    async def reset() -> None:
        await vaciar_catalogo(env.settings)
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(_RESET_STATE_SQL))
            await connection.execute(text(_RESET_LASTFM_SQL))
            await connection.execute(text("DELETE FROM listenbrainz_instance_state"))

    await reset()
    yield
    await reset()


async def _job(
    env: _Env, state: str, failure_class: str | None, terminal_at: datetime | None, reason: str | None = None
) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
        asset_id = await insertar_asset(connection) if state == "available" else None
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state, failure_class, failure_reason, "
                "resulting_asset_id, created_at, first_eligible_at, terminal_at) "
                "VALUES (:id, :t, :v, :s, :fc, :fr, :asset, :now, :now, :term)"
            ),
            {
                "id": job_id,
                "t": track_id,
                "v": f"v{job_id.hex}",
                "s": state,
                "fc": failure_class,
                "fr": reason,
                "asset": asset_id,
                "now": _ago(600),
                "term": terminal_at,
            },
        )
    return job_id


async def _import(
    env: _Env, user_id: uuid.UUID, state: str, failure_class: str | None, finished_at: datetime | None
) -> uuid.UUID:
    import_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO playlist_import (id, user_id, origin_provider, origin_external_id, state, "
                "failure_class, download_requested, created_at, finished_at) "
                "VALUES (:id, :u, 'spotify', :ext, :s, :fc, false, :now, :fin)"
            ),
            {
                "id": import_id,
                "u": user_id,
                "ext": uuid.uuid4().hex[:22],
                "s": state,
                "fc": failure_class,
                "now": _ago(600),
                "fin": finished_at,
            },
        )
    return import_id


async def _link(env: _Env, user_id: uuid.UUID, status: str) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :k, :c, 1, :s)"
            ),
            {"u": user_id, "n": f"Prov{user_id.hex[:8]}", "k": f"prov{user_id.hex[:8]}", "c": b"\x01sk", "s": status},
        )


async def _get(env: _Env, client: httpx.AsyncClient) -> httpx.Response:
    admin = await _account(env, "admin")
    response = await client.get(_PATH, headers=admin.headers)
    assert response.status_code == 200, response.text
    return response


def _provider(response: httpx.Response, provider_id: str) -> dict:
    return {item["id"]: item for item in response.json()["providers"]}[provider_id]


@pytest.mark.parametrize("ignored_class", ["not_found", "transient"])
async def test_youtube_failure_ignores_track_level_classes(
    env: _Env, client: httpx.AsyncClient, ignored_class: str
) -> None:
    await _job(env, "failed", "rate_limited", _ago(30))
    await _job(env, "failed", ignored_class, _ago(5))

    youtube = _provider(await _get(env, client), "youtube_music")

    assert youtube["last_failure"] == {
        "class": "rate_limited",
        "at": _ago(30).isoformat().replace("+00:00", "Z"),
    }


async def test_youtube_retry_in_queued_state_does_not_count(env: _Env, client: httpx.AsyncClient) -> None:
    await _job(env, "queued", "upstream_changed", None)

    youtube = _provider(await _get(env, client), "youtube_music")

    assert youtube["last_failure"] is None


async def test_youtube_last_success_is_terminal_at_of_latest_available(
    env: _Env, client: httpx.AsyncClient
) -> None:
    await _job(env, "available", None, _ago(90))
    await _job(env, "available", None, _ago(20))
    await _job(env, "failed", "forbidden", _ago(1))

    youtube = _provider(await _get(env, client), "youtube_music")

    assert youtube["last_success_at"] == _ago(20).isoformat().replace("+00:00", "Z")
    assert youtube["last_failure"]["class"] == "forbidden"


async def test_spotify_counts_unavailable_but_not_not_found(env: _Env, client: httpx.AsyncClient) -> None:
    user = await _account(env, "listener")
    await _import(env, user.user_id, "failed", "unavailable", _ago(30))
    await _import(env, user.user_id, "failed", "not_found", _ago(5))
    await _import(env, user.user_id, "finished", None, _ago(10))

    spotify = _provider(await _get(env, client), "spotify_import")

    assert spotify["last_failure"] == {
        "class": "unavailable",
        "at": _ago(30).isoformat().replace("+00:00", "Z"),
    }
    assert spotify["last_success_at"] == _ago(10).isoformat().replace("+00:00", "Z")


async def test_active_brake_is_reported_and_expired_brake_is_null(env: _Env, client: httpx.AsyncClient) -> None:
    until = datetime.now(timezone.utc) + timedelta(hours=1)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE acquisition_scheduler SET brake_level = 1, brake_until = :u, "
                "brake_reason = 'rate_limited' WHERE id = 1"
            ),
            {"u": until},
        )
    assert _provider(await _get(env, client), "youtube_music")["brake"] == {
        "level": 1,
        "until": until.isoformat().replace("+00:00", "Z"),
        "reason": "rate_limited",
    }

    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE acquisition_scheduler SET brake_until = :u WHERE id = 1"), {"u": _ago(5)}
        )
    assert _provider(await _get(env, client), "youtube_music")["brake"] is None


async def test_lastfm_counts_auth_error_links_and_reports_current_stop_reason(
    env: _Env, client: httpx.AsyncClient
) -> None:
    for status in ("auth_error", "auth_error", "linked"):
        await _link(env, (await _account(env, "listener")).user_id, status)
    stopped_at = _ago(15)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET stopped_at = :s, stop_reason = 'invalid_key' WHERE id = 1"),
            {"s": stopped_at},
        )

    lastfm = _provider(await _get(env, client), "lastfm")

    assert lastfm["links_needing_reconnect"] == 2
    assert lastfm["gate"] == {
        "stop_reason": "invalid_key",
        "stopped_at": stopped_at.isoformat().replace("+00:00", "Z"),
        "rate_limited_until": None,
        "pro_required_since": None,
    }


async def test_body_shape_is_closed_and_leaks_no_ids_or_reasons(env: _Env, client: httpx.AsyncClient) -> None:
    user = await _account(env, "listener")
    job_ids = [
        await _job(env, "failed", "rate_limited", _ago(30), reason=_REASON_MARK),
        await _job(env, "available", None, _ago(20)),
    ]
    import_ids = [
        await _import(env, user.user_id, "failed", "unavailable", _ago(30)),
        await _import(env, user.user_id, "finished", None, _ago(10)),
    ]
    await _link(env, user.user_id, "auth_error")

    response = await _get(env, client)

    body = response.json()
    assert set(body) == {"providers", "listenbrainz"}
    youtube, spotify, lastfm = body["providers"]
    assert set(body["listenbrainz"]) == {"token_configured", "capabilities"}
    assert set(youtube) == {"id", "configuration", "last_failure", "last_success_at", "brake"}
    assert set(youtube["last_failure"]) == {"class", "at"}
    assert set(spotify) == {"id", "configuration", "last_failure", "last_success_at"}
    assert set(lastfm) == {"id", "configuration", "gate", "links_needing_reconnect"}
    assert set(lastfm["gate"]) == {"stop_reason", "stopped_at", "rate_limited_until", "pro_required_since"}
    assert [p["id"] for p in body["providers"]] == ["youtube_music", "spotify_import", "lastfm"]
    assert _REASON_MARK not in response.text
    assert "failure_reason" not in response.text
    for secret in (*job_ids, *import_ids, user.user_id):
        assert str(secret) not in response.text
        assert secret.hex not in response.text


async def test_listener_gets_403(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")

    response = await client.get(_PATH, headers=listener.headers)

    assert response.status_code == 403, response.text


async def test_response_is_no_store(env: _Env, client: httpx.AsyncClient) -> None:
    response = await _get(env, client)

    assert response.headers["cache-control"] == "no-store"


# --- ListenBrainz -------------------------------------------------------------------------------

_FAKE_TOKEN = "00000000-0000-4000-8000-000000000000"
_LABS_HOST = "labs.api.listenbrainz.org"
_CAPABILITIES = ["similar_artists", "artist_tags", "artist_top_tracks", "tag_tracks", "track_duration"]
_TEST_PATH = "/api/v1/admin/providers/listenbrainz/test"
_NEIGHBOUR = [{"artist_mbid": "a", "name": "Pink Floyd", "score": 10}]
_TOP = [{"recording_mbid": "11111111-2222-4333-8444-555555555555", "recording_name": "Kashmir", "length": 1000}]


def _with_token(monkeypatch: pytest.MonkeyPatch, token: str | None) -> None:
    monkeypatch.setattr(
        "melora.interfaces.http.app.load_listenbrainz_token",
        lambda: None if token is None else ListenBrainzToken(value=token),
    )


def _fake_upstream(
    monkeypatch: pytest.MonkeyPatch, labs: httpx.Response, top: httpx.Response | None = None
) -> list[httpx.Request]:
    """Sustituye el sondeo por el real contra un transporte simulado: no sale ninguna petición."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == _LABS_HOST:
            return labs
        assert top is not None, "no debía llamarse a top-recordings"
        return top

    async def probe(_real_adapter: object, token: str | None):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
        adapter = ListenBrainzAdapter(client=client, pacer=ServicePacer(min_interval_seconds=0.0), version="1.0.0")
        try:
            return await probe_listenbrainz(adapter, token)
        finally:
            await client.aclose()

    monkeypatch.setattr("melora.interfaces.http.app.probe_listenbrainz", probe)
    return requests


async def _seed_failures(env: _Env, capability: str, failures: int, minutes_ago: int) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, failing_since, "
                "last_failure_reason) VALUES (:c, :n, now() - make_interval(mins => :m), 'unavailable')"
            ),
            {"c": capability, "n": failures, "m": minutes_ago},
        )


async def test_listenbrainz_without_health_rows_reports_all_capabilities_unknown(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, None)

    body = (await _get(env, client)).json()

    assert body["listenbrainz"] == {
        "token_configured": False,
        "capabilities": [{"id": capability, "state": "unknown"} for capability in _CAPABILITIES],
    }
    assert [p["id"] for p in body["providers"]] == ["youtube_music", "spotify_import", "lastfm"]


async def test_listenbrainz_sustained_failures_show_failing_and_short_streak_does_not(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, None)
    await _seed_failures(env, "similar_artists", 3, 20)
    await _seed_failures(env, "artist_tags", 3, 5)

    states = {c["id"]: c["state"] for c in (await _get(env, client)).json()["listenbrainz"]["capabilities"]}

    assert states["similar_artists"] == "failing"
    assert states["artist_tags"] == "ok"
    assert states["tag_tracks"] == "unknown"


async def test_listenbrainz_token_configured_is_true_and_the_token_is_never_in_the_body(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)

    response = await _get(env, client)

    assert response.json()["listenbrainz"]["token_configured"] is True
    assert _FAKE_TOKEN not in response.text


async def test_listenbrainz_test_ok_with_token_asks_labs_and_top_recordings(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)
    requests = _fake_upstream(
        monkeypatch, httpx.Response(200, content=json.dumps(_NEIGHBOUR).encode()), httpx.Response(200, content=json.dumps(_TOP).encode())
    )
    admin = await _account(env, "admin")

    response = await client.post(_TEST_PATH, headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["result"], body["reason"], body["token_configured"]) == ("ok", None, True)
    assert [r.url.host for r in requests] == [_LABS_HOST, "api.listenbrainz.org"]
    assert _FAKE_TOKEN not in response.text


async def test_listenbrainz_test_without_token_only_probes_labs(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, None)
    requests = _fake_upstream(monkeypatch, httpx.Response(200, content=json.dumps(_NEIGHBOUR).encode()))
    admin = await _account(env, "admin")

    response = await client.post(_TEST_PATH, headers=admin.headers)

    body = response.json()
    assert (body["result"], body["reason"], body["token_configured"]) == ("ok", None, False)
    assert [r.url.host for r in requests] == [_LABS_HOST]


async def test_listenbrainz_test_reports_token_rejected_when_top_recordings_answers_401(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)
    _fake_upstream(
        monkeypatch, httpx.Response(200, content=json.dumps(_NEIGHBOUR).encode()), httpx.Response(401, content=_FAKE_TOKEN.encode())
    )
    admin = await _account(env, "admin")

    response = await client.post(_TEST_PATH, headers=admin.headers)

    body = response.json()
    assert (body["result"], body["reason"], body["token_configured"]) == ("failed", "token_rejected", True)
    assert _FAKE_TOKEN not in response.text


async def test_listenbrainz_test_reports_labs_unavailable_on_5xx(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)
    requests = _fake_upstream(monkeypatch, httpx.Response(503))
    admin = await _account(env, "admin")

    response = await client.post(_TEST_PATH, headers=admin.headers)

    body = response.json()
    assert (body["result"], body["reason"]) == ("failed", "labs_unavailable")
    assert [r.url.host for r in requests] == [_LABS_HOST]


async def test_listenbrainz_test_reports_rate_limited_on_429_from_labs(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, None)
    _fake_upstream(monkeypatch, httpx.Response(429))
    admin = await _account(env, "admin")

    response = await client.post(_TEST_PATH, headers=admin.headers)

    body = response.json()
    assert (body["result"], body["reason"]) == ("failed", "rate_limited")


async def test_listenbrainz_test_while_another_is_running_gets_429(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_probe(_adapter: object, _token: str | None):
        started.set()
        await release.wait()
        return await probe_listenbrainz(
            ListenBrainzAdapter(
                client=httpx.AsyncClient(
                    transport=httpx.MockTransport(lambda r: httpx.Response(200, content=json.dumps(_NEIGHBOUR).encode())),
                    trust_env=False,
                ),
                pacer=ServicePacer(min_interval_seconds=0.0),
                version="1.0.0",
            ),
            None,
        )

    monkeypatch.setattr("melora.interfaces.http.app.probe_listenbrainz", slow_probe)
    admin = await _account(env, "admin")

    first = asyncio.create_task(client.post(_TEST_PATH, headers=admin.headers))
    await asyncio.wait_for(started.wait(), timeout=10)
    second = await client.post(_TEST_PATH, headers=admin.headers)
    release.set()
    first_response = await first

    assert second.status_code == 429, second.text
    assert int(second.headers["Retry-After"]) >= 1
    assert _FAKE_TOKEN not in second.text
    assert first_response.status_code == 200, first_response.text


async def test_listenbrainz_test_is_forbidden_to_a_listener(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_token(monkeypatch, _FAKE_TOKEN)
    listener = await _account(env, "listener")

    response = await client.post(_TEST_PATH, headers=listener.headers)

    assert response.status_code == 403, response.text
