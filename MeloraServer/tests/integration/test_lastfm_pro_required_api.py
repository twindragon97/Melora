"""La API ante «Last.fm requiere Pro», por la app real (rol `melora_app`) contra la base de pruebas.

Sin red real: el cliente HTTP de Last.fm es un `httpx.MockTransport` que contesta por `method`. El 33 tiene la forma
real: HTTP 403 con `{"error": 33, "message": "Pro Required - ..."}`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text

from melora.platform.config import LastFmCredentials
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)
from tests.integration.test_scheduler_claim import _RESET_STATE_SQL

_RESET_GATE_SQL = (
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, rate_limited_until = NULL, "
    "consecutive_rate_limits = 0, pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = NULL WHERE id = 1"
)
_MARK_PRO_SQL = (
    "UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() + interval '1 hour' "
    "WHERE id = 1"
)
_NOTICE_SQL = (
    "SELECT pro_required_since, pro_probe_due_at, love_reconcile_requested_at "
    "FROM lastfm_instance_state WHERE id = 1"
)
_PRO_BODY = {"error": 33, "message": "Pro Required - this method requires a Last.fm Pro subscription"}
_PROVIDERS = "/api/v1/admin/providers"
_TEST_LASTFM = "/api/v1/admin/providers/lastfm/test"
_ME_LASTFM = "/api/v1/me/integrations/lastfm"


class _Stubs:
    """Lo que contestará Last.fm, por método."""

    def __init__(self) -> None:
        self.responses: dict[str, httpx.Response] = {}
        self.methods_called: list[str] = []

    def set_json(self, method: str, status: int, body: dict) -> None:
        self.responses[method] = httpx.Response(status, json=body)


@pytest.fixture(autouse=True)
async def stubs(env: _Env, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Stubs]:  # noqa: F811
    state = _Stubs()
    state.set_json("auth.getToken", 200, {"token": "TOKEN-SECRETO-4471"})
    state.set_json("artist.getTopTags", 200, {"toptags": {"tag": []}})
    state.set_json("auth.getSession", 200, {"session": {"name": "Doble", "key": "sk-doble"}})

    def handler(request: httpx.Request) -> httpx.Response:
        method = parse_qs(request.content.decode())["method"][0]
        state.methods_called.append(method)
        return state.responses[method]

    monkeypatch.setattr(
        "melora.interfaces.http.app.build_lastfm_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(
        "melora.interfaces.http.app.load_lastfm_credentials", lambda: LastFmCredentials("key", "secret")
    )
    monkeypatch.setenv("MELORA_PUBLIC_URL", "https://melora.test")

    async def reset() -> None:
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(_RESET_STATE_SQL))
            await connection.execute(text(_RESET_GATE_SQL))

    await reset()
    try:
        yield state
    finally:
        await reset()


async def _notice(env: _Env):  # noqa: F811
    async with env.owner_engine.connect() as connection:
        return (await connection.execute(text(_NOTICE_SQL))).one()


async def _owner_sql(env: _Env, sql: str, **params) -> None:  # noqa: F811
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _lastfm_provider(env: _Env, client: httpx.AsyncClient) -> dict:  # noqa: F811
    admin = await _account(env, "admin")
    response = await client.get(_PROVIDERS, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["providers"]}["lastfm"]


async def _probe(env: _Env, client: httpx.AsyncClient) -> dict:  # noqa: F811
    admin = await _account(env, "admin")
    response = await client.post(_TEST_LASTFM, headers=admin.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _seed_linked_listener(env: _Env, *, readiness: str | None = None):  # noqa: F811
    listener = await _account(env, "listener")
    await _owner_sql(
        env,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext, "
        "session_key_key_version, status) VALUES (:u, 'Orig', 'orig', :c, 1, 'linked')",
        u=listener.user_id,
        c=b"\x01sk-semilla",
    )
    await _owner_sql(env, "INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=listener.user_id)
    if readiness is not None:
        await _owner_sql(
            env,
            "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
            "dimensions, next_eval_at, evaluated_at) VALUES (:u, :s, :s, :r, CAST('{}' AS jsonb), "
            "now() + interval '1 day', now())",
            u=listener.user_id,
            s=readiness,
            r="insufficient_signals" if readiness == "insufficient" else "warming",
        )
    return listener


async def test_un_33_en_la_lectura_marca_la_puerta_y_la_lista_de_proveedores_lo_muestra(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    stubs.set_json("artist.getTopTags", 403, _PRO_BODY)

    body = await _probe(env, client)

    assert (body["result"], body["reason"]) == ("failed", "pro_required")
    assert stubs.methods_called == ["auth.getToken", "artist.getTopTags"]
    row = await _notice(env)
    assert row.pro_required_since is not None and row.pro_probe_due_at is not None
    provider = await _lastfm_provider(env, client)
    assert provider["gate"]["pro_required_since"].endswith("Z")
    assert provider["gate"]["stop_reason"] is None
    assert provider["configuration"] == "configured"


async def test_un_200_en_la_lectura_limpia_el_aviso_y_pide_la_reconciliacion(
    env: _Env, client: httpx.AsyncClient, stubs: _Stubs  # noqa: F811
) -> None:
    await _owner_sql(env, _MARK_PRO_SQL)
    assert (await _lastfm_provider(env, client))["gate"]["pro_required_since"] is not None

    body = await _probe(env, client)

    assert (body["result"], body["reason"]) == ("ok", None)
    row = await _notice(env)
    assert row.pro_required_since is None and row.pro_probe_due_at is None
    assert row.love_reconcile_requested_at is not None
    assert (await _lastfm_provider(env, client))["gate"]["pro_required_since"] is None


async def test_con_el_aviso_la_tarjeta_del_usuario_dice_pro_pausa_y_deriva_el_motivo(
    env: _Env, client: httpx.AsyncClient  # noqa: F811
) -> None:
    listener = await _seed_linked_listener(env, readiness="insufficient")
    await _owner_sql(env, _MARK_PRO_SQL)

    response = await client.get(_ME_LASTFM, headers=listener.headers)

    assert response.status_code == 200, response.text
    card = response.json()
    assert card["instance"]["pro_required"] is True
    assert card["instance"]["state"] == "configured"
    assert card["loved_sync"]["state"] == "paused"
    assert card["loved_sync"]["paused_reason"] == "lastfm_pro_required"
    assert card["personalization"]["state"] == "insufficient"
    assert card["personalization"]["reason_code"] == "lastfm_pro_required"


async def test_sin_aviso_nada_se_marca_ni_se_pausa(env: _Env, client: httpx.AsyncClient) -> None:  # noqa: F811
    listener = await _seed_linked_listener(env, readiness="insufficient")

    provider = await _lastfm_provider(env, client)
    response = await client.get(_ME_LASTFM, headers=listener.headers)

    assert provider["gate"]["pro_required_since"] is None
    assert response.status_code == 200, response.text
    card = response.json()
    assert card["instance"]["pro_required"] is False
    assert card["loved_sync"]["paused_reason"] is None
    assert card["personalization"]["reason_code"] == "insufficient_signals"


async def test_completar_el_vinculo_pide_la_reconciliacion(env: _Env, client: httpx.AsyncClient) -> None:  # noqa: F811
    listener = await _account(env, "listener")
    assert (await _notice(env)).love_reconcile_requested_at is None

    start = await client.post(_ME_LASTFM + "/link", headers=listener.headers)
    assert start.status_code == 201, start.text
    confirm = await client.post(_ME_LASTFM + "/link/confirm", headers=listener.headers)

    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["state"] == "linked"
    assert (await _notice(env)).love_reconcile_requested_at is not None
