"""`GET /api/v1/me/recommendation-providers` contra la base de pruebas, por la app real.

La puerta de Last.fm se lee de `lastfm_instance_state`; la clave se simula en el módulo de la app (el valor no
importa, sólo que exista). Se siembra con el rol propietario y se restaura la fila al terminar.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)

_PATH = "/api/v1/me/recommendation-providers"
_RESET_LASTFM_SQL = (
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, rate_limited_until = NULL, "
    "consecutive_rate_limits = 0, pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1"
)
_CAPABILITIES = ["similar_artists", "artist_tags", "artist_top_tracks", "tag_tracks", "track_duration"]
# Sin token ListenBrainz no sirve el material por artista.
_PUBLIC_CAPABILITIES = [name for name in _CAPABILITIES if name != "artist_top_tracks"]


@pytest.fixture(autouse=True)
async def _clean_gate(env: _Env) -> AsyncIterator[None]:
    async def reset() -> None:
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(_RESET_LASTFM_SQL))
            await connection.execute(text("DELETE FROM listenbrainz_instance_state"))

    await reset()
    try:
        yield
    finally:
        await reset()


def _lastfm_key(monkeypatch: pytest.MonkeyPatch, configured: bool) -> None:
    monkeypatch.setattr(
        "melora.interfaces.http.app.load_lastfm_credentials", lambda: object() if configured else None
    )


def _listenbrainz_token(monkeypatch: pytest.MonkeyPatch, configured: bool) -> None:
    """Fija si la instancia tiene token sin leer ningún token real: sólo importa que exista."""
    monkeypatch.setattr(
        "melora.personalization.graph_inputs_reader.listenbrainz_token_is_configured", lambda: configured
    )


async def _get(env: _Env, client: httpx.AsyncClient) -> dict:
    listener = await _account(env, "listener")
    response = await client.get(_PATH, headers=listener.headers)
    assert response.status_code == 200, response.text
    return response.json()


def _by_id(body: dict) -> dict:
    return {provider["id"]: provider for provider in body["providers"]}


async def test_open_gate_with_key_reports_lastfm_active_with_every_capability(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, True)

    providers = _by_id(await _get(env, client))

    assert providers["lastfm"] == {"id": "lastfm", "state": "active", "capabilities": _CAPABILITIES}


async def test_pro_required_reports_lastfm_paused(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, True)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET pro_required_since = :s, pro_probe_due_at = :s WHERE id = 1"),
            {"s": datetime.now(timezone.utc)},
        )

    providers = _by_id(await _get(env, client))

    assert providers["lastfm"] == {"id": "lastfm", "state": "paused", "capabilities": []}


async def test_stopped_gate_reports_lastfm_unavailable(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, True)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'invalid_key' WHERE id = 1")
        )

    providers = _by_id(await _get(env, client))

    assert providers["lastfm"] == {"id": "lastfm", "state": "unavailable", "capabilities": []}


async def test_without_key_there_is_no_lastfm_entry(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, False)

    providers = _by_id(await _get(env, client))

    assert "lastfm" not in providers
    assert "listenbrainz" in providers


async def test_listenbrainz_is_always_listed_and_offers_only_public_capabilities_without_a_token(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, True)
    _listenbrainz_token(monkeypatch, False)

    body = await _get(env, client)

    assert [provider["id"] for provider in body["providers"]] == ["lastfm", "listenbrainz"]
    assert _by_id(body)["listenbrainz"] == {
        "id": "listenbrainz",
        "state": "active",
        "capabilities": _PUBLIC_CAPABILITIES,
    }


async def test_listenbrainz_offers_every_capability_with_a_token(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, True)
    _listenbrainz_token(monkeypatch, True)

    body = await _get(env, client)

    assert _by_id(body)["listenbrainz"] == {"id": "listenbrainz", "state": "active", "capabilities": _CAPABILITIES}


async def test_body_shape_is_closed(env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _lastfm_key(monkeypatch, True)

    body = await _get(env, client)

    assert set(body) == {"providers"}
    for provider in body["providers"]:
        assert set(provider) == {"id", "state", "capabilities"}


async def _seed_failure(env: _Env, capability: str) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, failing_since, "
                "last_failure_reason) VALUES (:capability, 9, now() - interval '1 hour', 'unavailable')"
            ),
            {"capability": capability},
        )


async def test_every_public_capability_failing_pauses_listenbrainz_without_leaking_health_detail(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, False)
    _listenbrainz_token(monkeypatch, False)
    for capability in _PUBLIC_CAPABILITIES:
        await _seed_failure(env, capability)

    response = await client.get(_PATH, headers=(await _account(env, "listener")).headers)

    assert response.status_code == 200, response.text
    assert response.json()["providers"] == [{"id": "listenbrainz", "state": "paused", "capabilities": []}]
    assert "consecutive" not in response.text
    assert "failing_since" not in response.text
    assert "unavailable" not in response.text


async def test_a_failing_capability_is_left_out_while_the_others_stay_active(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, False)
    _listenbrainz_token(monkeypatch, True)
    await _seed_failure(env, "similar_artists")

    providers = _by_id(await _get(env, client))

    assert providers["listenbrainz"]["state"] == "active"
    assert "similar_artists" not in providers["listenbrainz"]["capabilities"]
    assert "artist_top_tracks" in providers["listenbrainz"]["capabilities"]


async def test_a_short_failure_streak_does_not_count_as_sustained(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lastfm_key(monkeypatch, False)
    _listenbrainz_token(monkeypatch, False)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, failing_since, "
                "last_failure_reason) VALUES ('similar_artists', 9, now() - interval '1 minute', 'unavailable')"
            )
        )

    providers = _by_id(await _get(env, client))

    assert providers["listenbrainz"]["capabilities"] == _PUBLIC_CAPABILITIES


async def test_without_a_session_it_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get(_PATH)

    assert response.status_code == 401, response.text
