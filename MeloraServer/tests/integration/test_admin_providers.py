"""`GET /api/v1/admin/providers` contra `melora_ci`.

La peticion va por la app real (rol `melora_app`): si la migracion 0069 no le diera `SELECT` sobre las
columnas que lee el lector, la ruta daria 503. Se siembra con el rol propietario.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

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
    assert set(body) == {"providers"}
    youtube, spotify, lastfm, listenbrainz = body["providers"]
    assert set(listenbrainz) == {"id", "token_configured", "capabilities"}
    assert set(youtube) == {"id", "configuration", "last_failure", "last_success_at", "brake"}
    assert set(youtube["last_failure"]) == {"class", "at"}
    assert set(spotify) == {"id", "configuration", "last_failure", "last_success_at"}
    assert set(lastfm) == {"id", "configuration", "gate", "links_needing_reconnect"}
    assert set(lastfm["gate"]) == {"stop_reason", "stopped_at", "rate_limited_until", "pro_required_since"}
    assert [p["id"] for p in body["providers"]] == ["youtube_music", "spotify_import", "lastfm", "listenbrainz"]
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
