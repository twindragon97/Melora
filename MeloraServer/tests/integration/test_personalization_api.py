"""Integración de los ajustes, de la clave `personalization` y del evento SSE.

Rutas con el rol `api` sobre `create_app` real y `melora_ci`; el SQL y los permisos de `api` se ejecutan
de verdad. El evento se prueba con la escucha real: `NOTIFY` emitido con `notify_status_changed` dentro
de una transacción, `LISTEN` real, hub real y streams `/api/v1/events` abiertos de verdad.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.lastfm.personalization_notify import PERSONALIZATION_CHANNEL, notify_status_changed
from melora.lastfm.signal_purge import PostgresSignalPurger, purge_and_publish
from melora.platform.config import Settings
from tests.integration.test_catalog_own_download_state import _client, _owner_execute
from tests.integration.test_lastfm_t2 import BASE, FakeGateway, Stack, stack  # noqa: F401
from tests.integration.test_list_download_progress import _PREFIX, _account, _login
from tests.integration.test_realtime_end_to_end import SizedCall, _notify, _running

pytestmark = pytest.mark.asyncio

SETTINGS_URL = "/api/v1/me/personalization/settings"
EVENT = "personalization.status_changed"
EVALUATED_AT = dt.datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=dt.timezone.utc)
LOOSE_PREFIXES = ("t21-%", f"{_PREFIX}%")


@pytest.fixture(autouse=True)
async def _migrated_and_clean(test_db_env: Settings):
    async def clean() -> None:
        await _owner_execute(test_db_env, "TRUNCATE audit_event")
        for prefix in LOOSE_PREFIXES:
            await _owner_execute(test_db_env, "DELETE FROM app_user WHERE username LIKE :p", {"p": prefix})

    await apply_migrations()
    await clean()
    yield
    await clean()


async def _owner_rows(settings: Settings, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql), params)).mappings())
    finally:
        await engine.dispose()


async def _seed_readiness(
    settings: Settings,
    user_id: uuid.UUID,
    *,
    published: str = "insufficient",
    reason: str = "insufficient_signals",
    engine: str | None = None,
    next_eval: str = "now() + interval '1 day'",
) -> None:
    await _owner_execute(
        settings,
        "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
        "dimensions, next_eval_at, evaluated_at) VALUES (:u, :e, :p, :r, CAST(:d AS jsonb), "
        f"{next_eval}, :at)",
        {
            "u": user_id, "e": engine or published, "p": published, "r": reason,
            "d": '{"marca_interna": 7}', "at": EVALUATED_AT,
        },
    )


async def _settings_rows(settings: Settings) -> list[Any]:
    return await _owner_rows(
        settings, "SELECT user_id, use_listening_history FROM personalization_settings ORDER BY user_id"
    )


async def _next_eval(settings: Settings, user_id: uuid.UUID) -> dt.datetime:
    rows = await _owner_rows(
        settings, "SELECT next_eval_at FROM personalization_readiness WHERE user_id = :u", u=user_id
    )
    return rows[0]["next_eval_at"]


def _shape(value: str) -> str:
    return re.sub(r"\d", "0", value)


# 1. Aislamiento -----------------------------------------------------------------------------------


async def test_put_de_a_no_cambia_lo_de_b_ni_su_readiness(stack: Stack, test_db_env: Settings) -> None:
    a_id, a = await stack.login()
    b_id, b = await stack.login()
    await _seed_readiness(test_db_env, a_id)
    await _seed_readiness(test_db_env, b_id)
    b_before = await _next_eval(test_db_env, b_id)

    assert (await stack.client.put(SETTINGS_URL, headers=a, json={"use_listening_history": False})).status_code == 200

    assert (await stack.client.get(SETTINGS_URL, headers=b)).json() == {"use_listening_history": True}
    assert [row["user_id"] for row in await _settings_rows(test_db_env)] == [a_id]
    assert await _next_eval(test_db_env, b_id) == b_before, "el UPDATE de readiness tocó la fila de B"
    # La lectura de A tampoco ve la fila de B.
    await stack.client.put(SETTINGS_URL, headers=b, json={"use_listening_history": False})
    other = await stack.client.get(SETTINGS_URL, headers=a)
    assert other.json() == {"use_listening_history": False}
    a_id2, c = await stack.login()
    assert (await stack.client.get(SETTINGS_URL, headers=c)).json() == {"use_listening_history": True}


async def test_a_sin_fila_no_lee_la_de_b(stack: Stack, test_db_env: Settings) -> None:
    _, a = await stack.login()
    b_id, b = await stack.login()
    await stack.client.put(SETTINGS_URL, headers=b, json={"use_listening_history": False})
    assert (await stack.client.get(SETTINGS_URL, headers=a)).json() == {"use_listening_history": True}
    assert len(await _settings_rows(test_db_env)) == 1


async def test_user_id_en_el_cuerpo_es_422_y_no_escribe(stack: Stack, test_db_env: Settings) -> None:
    a_id, a = await stack.login()
    b_id, _ = await stack.login()
    response = await stack.client.put(
        SETTINGS_URL, headers=a, json={"use_listening_history": False, "user_id": str(b_id)}
    )
    assert response.status_code == 422
    assert await _settings_rows(test_db_env) == []


async def test_el_valor_no_booleano_es_422(stack: Stack, test_db_env: Settings) -> None:
    _, a = await stack.login()
    for body in ({"use_listening_history": "false"}, {"use_listening_history": 0}, {}):
        assert (await stack.client.put(SETTINGS_URL, headers=a, json=body)).status_code == 422
    assert await _settings_rows(test_db_env) == []


async def test_personalization_de_a_no_devuelve_la_fila_de_b(stack: Stack, test_db_env: Settings) -> None:
    a_id, a = await stack.login()
    b_id, b = await stack.login()
    await stack.seed_link(a_id)
    await stack.seed_link(b_id, username="Otra")
    await _seed_readiness(test_db_env, b_id, published="warming", reason="warming")

    mine = (await stack.client.get(BASE, headers=a)).json()["personalization"]
    theirs = (await stack.client.get(BASE, headers=b)).json()["personalization"]
    assert (mine["state"], mine["reason_code"], mine["evaluated_at"]) == (
        "insufficient", "insufficient_signals", None,
    )
    assert (theirs["state"], theirs["reason_code"]) == ("warming", "warming")


# 2. Settings --------------------------------------------------------------------------------------


async def test_get_sin_fila_no_la_crea(stack: Stack, test_db_env: Settings) -> None:
    _, a = await stack.login()
    before = await _settings_rows(test_db_env)
    response = await stack.client.get(SETTINGS_URL, headers=a)
    assert response.status_code == 200 and response.json() == {"use_listening_history": True}
    assert await _settings_rows(test_db_env) == before == []


async def test_dos_put_dejan_una_fila_y_gana_la_ultima(stack: Stack, test_db_env: Settings) -> None:
    a_id, a = await stack.login()
    for value in (False, True, False):
        response = await stack.client.put(SETTINGS_URL, headers=a, json={"use_listening_history": value})
        assert response.json() == {"use_listening_history": value}
    rows = await _settings_rows(test_db_env)
    assert [(row["user_id"], row["use_listening_history"]) for row in rows] == [(a_id, False)]
    assert (await stack.client.get(SETTINGS_URL, headers=a)).json() == {"use_listening_history": False}


async def test_put_adelanta_next_eval_con_fila_de_readiness_y_no_la_crea_sin_ella(
    stack: Stack, test_db_env: Settings
) -> None:
    with_row_id, with_row = await stack.login()
    without_id, without = await stack.login()
    await _seed_readiness(test_db_env, with_row_id)
    far = await _next_eval(test_db_env, with_row_id)

    await stack.client.put(SETTINGS_URL, headers=with_row, json={"use_listening_history": False})
    await stack.client.put(SETTINGS_URL, headers=without, json={"use_listening_history": False})

    assert await _next_eval(test_db_env, with_row_id) < far - dt.timedelta(hours=1)
    rows = await _owner_rows(
        test_db_env, "SELECT user_id FROM personalization_readiness WHERE user_id = :u", u=without_id
    )
    assert rows == []


async def test_settings_sin_lastfm_y_tras_desvincular_sigue(stack: Stack, test_db_env: Settings) -> None:
    user_id, header = await stack.login()
    assert (await stack.client.get(SETTINGS_URL, headers=header)).status_code == 200  # sin vínculo
    await stack.seed_link(user_id)
    await stack.client.put(SETTINGS_URL, headers=header, json={"use_listening_history": False})

    assert (await stack.client.delete(BASE + "/link", headers=header)).status_code == 204

    assert (await stack.client.get(SETTINGS_URL, headers=header)).json() == {"use_listening_history": False}
    assert len(await _settings_rows(test_db_env)) == 1


async def test_sin_token_es_401(stack: Stack) -> None:
    assert (await stack.client.get(SETTINGS_URL)).status_code == 401
    assert (await stack.client.put(SETTINGS_URL, json={"use_listening_history": False})).status_code == 401


# 3. Clave `personalization` ------------------------------------------------------------------------


def _assert_clean_key(response: Any, expected_status: int) -> dict[str, Any]:
    assert response.status_code == expected_status, response.text
    body = response.json()
    assert set(body["personalization"]) == {"state", "reason_code", "evaluated_at"}
    assert "engine_state" not in response.text and "dimensions" not in response.text
    assert "marca_interna" not in response.text
    return body["personalization"]


async def test_las_cuatro_rutas_llevan_la_clave(stack: Stack, test_db_env: Settings) -> None:
    user_id, header = await stack.login()
    got = _assert_clean_key(await stack.client.get(BASE, headers=header), 200)
    assert (got["state"], got["reason_code"], got["evaluated_at"]) == ("insufficient", "not_linked", None)

    started = _assert_clean_key(await stack.start(header), 201)
    assert (started["state"], started["reason_code"]) == ("insufficient", "not_linked")

    confirmed = _assert_clean_key(await stack.confirm(header), 200)
    assert (confirmed["state"], confirmed["reason_code"], confirmed["evaluated_at"]) == (
        "insufficient", "insufficient_signals", None,
    )

    retried = _assert_clean_key(await stack.client.post(BASE + "/scrobbles/retry", headers=header), 200)
    assert (retried["state"], retried["reason_code"]) == ("insufficient", "insufficient_signals")


async def test_con_fila_warming_y_fecha_con_la_forma_de_las_demas(stack: Stack, test_db_env: Settings) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id)
    await _seed_readiness(test_db_env, user_id, published="warming", reason="warming")
    response = await stack.client.get(BASE, headers=header)
    key = _assert_clean_key(response, 200)
    assert (key["state"], key["reason_code"]) == ("warming", "warming")
    assert _shape(key["evaluated_at"]) == _shape(response.json()["linked_at"])
    assert key["evaluated_at"].startswith("2026-01-02T03:04:05")


async def test_lo_publicado_como_ready_se_sirve_tal_cual(stack: Stack, test_db_env: Settings) -> None:
    """El par lo decide `publish_state`, que sólo publica `ready` con un mix; la lectura no lo rehace."""
    user_id, header = await stack.login()
    await stack.seed_link(user_id)
    await _seed_readiness(test_db_env, user_id, published="ready", reason="ready", engine="ready")
    key = _assert_clean_key(await stack.client.get(BASE, headers=header), 200)
    assert (key["state"], key["reason_code"]) == ("ready", "ready")


async def test_al_desvincular_pasa_a_not_linked_aunque_quede_la_fila(stack: Stack, test_db_env: Settings) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id)
    await _seed_readiness(test_db_env, user_id, published="warming", reason="warming")
    assert (await stack.client.delete(BASE + "/link", headers=header)).status_code == 204
    key = _assert_clean_key(await stack.client.get(BASE, headers=header), 200)
    assert (key["state"], key["reason_code"], key["evaluated_at"]) == ("insufficient", "not_linked", None)


# 4. SSE -------------------------------------------------------------------------------------------


@pytest.fixture
def realtime_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")


async def _emit(settings: Settings, user_id: uuid.UUID, state: str, reason: str, *, commit: bool = True) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await notify_status_changed(connection, user_id, state, reason)
            if commit:
                await transaction.commit()
            else:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _publish(settings: Settings, user_id: uuid.UUID, state: str, reason: str) -> None:
    await _owner_execute(
        settings,
        "UPDATE personalization_readiness SET published_state = :s, reason_code = :r WHERE user_id = :u",
        {"s": state, "r": reason, "u": user_id},
    )


async def _open(app: Any, client: Any, account: Any) -> SizedCall:
    call = SizedCall(app, "/api/v1/events", await _login(client, account))
    call.start()
    assert [(await call.next_block())[0], (await call.next_block())[0]] == ["hello", "downloads.snapshot"]
    return call


async def _drain(call: SizedCall, seconds: float) -> list[tuple[str, dict[str, Any]]]:
    seen: list[tuple[str, dict[str, Any]]] = []
    try:
        async with asyncio.timeout(seconds):
            while True:
                seen.append(await call.next_block())
    except TimeoutError:
        return seen


async def test_el_evento_llega_al_dueno_y_no_al_ajeno_con_notify_real(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-a")
    await _seed_link(test_db_env, owner_id)
    stranger, stranger_id = await _account(test_db_env, "pz-b")
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    await _seed_readiness(test_db_env, stranger_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        own_call = await _open(app, client, owner)
        foreign_call = await _open(app, client, stranger)
        try:
            await _emit(test_db_env, owner_id, "warming", "warming")
            assert await own_call.next_block() == (EVENT, {"state": "warming", "reason_code": "warming"})
            assert await _drain(foreign_call, 1.5) == []
            assert await _drain(own_call, 1.0) == []
        finally:
            await own_call.disconnect()
            await foreign_call.disconnect()


async def test_una_carga_con_state_falsificado_no_cambia_lo_entregado(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-forged")
    await _seed_link(test_db_env, owner_id)
    await _seed_readiness(test_db_env, owner_id, published="insufficient", reason="insufficient_signals")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            forged = json.dumps({"user_id": str(owner_id), "state": "ready", "reason_code": "ready"})
            await _notify(test_db_env, PERSONALIZATION_CHANNEL, forged)
            assert await call.next_block() == (
                EVENT, {"state": "insufficient", "reason_code": "insufficient_signals"},
            )
        finally:
            await call.disconnect()


async def test_un_rollback_de_la_transaccion_emisora_no_produce_evento(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-rollback")
    await _seed_readiness(test_db_env, owner_id)
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            await _emit(test_db_env, owner_id, "warming", "warming", commit=False)
            assert await _drain(call, 1.5) == []
            await _emit(test_db_env, owner_id, "insufficient", "insufficient_signals")
            assert (await call.next_block())[0] == EVENT  # el canal sigue vivo
        finally:
            await call.disconnect()


async def test_una_rafaga_del_mismo_usuario_llega_como_un_solo_evento(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-burst")
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            for _ in range(6):
                await _emit(test_db_env, owner_id, "warming", "warming")
            events = [event for event, _ in await _drain(call, 2.0)]
            assert events == [EVENT]
        finally:
            await call.disconnect()


async def test_una_carga_malformada_no_tira_el_puente(realtime_on: None, test_db_env: Settings) -> None:
    owner, owner_id = await _account(test_db_env, "pz-bad")
    await _seed_link(test_db_env, owner_id)
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            valid = {"user_id": str(owner_id), "state": "warming", "reason_code": "warming"}
            for payload in (
                "no es json",
                "[]",
                json.dumps({**valid, "extra": 1}),
                json.dumps({**valid, "user_id": "no-uuid"}),
                json.dumps({**valid, "state": ""}),
                json.dumps({**valid, "state": 5}),
                '{"user_id": "x", "user_id": "y", "state": "a", "reason_code": "b"}',
                json.dumps({**valid, "reason_code": "x" * 500}),
            ):
                await _notify(test_db_env, PERSONALIZATION_CHANNEL, payload)
            assert await _drain(call, 1.5) == []
            await _emit(test_db_env, owner_id, "warming", "warming")
            assert await call.next_block() == (EVENT, {"state": "warming", "reason_code": "warming"})
        finally:
            await call.disconnect()


# 5. Reintento del listener ---------------------------------------------------------------------------


async def test_medicion_un_cambio_perdido_con_la_escucha_caida_no_se_reavisa_al_reconectar(
    realtime_on: None, test_db_env: Settings
) -> None:
    """Mide, no aprueba: documenta que `on_reconnect` no hace resync de `melora_personalization`.

    La escucha se cae, el estado publicado cambia mientras está caída (su NOTIFY no tiene a quién llegar) y,
    tras reconectar, el stream abierto no recibe `personalization.status_changed`.
    """
    owner, owner_id = await _account(test_db_env, "pz-resync")
    await _seed_readiness(test_db_env, owner_id, published="insufficient", reason="insufficient_signals")
    app = create_app(settings=test_db_env)
    listener = app.state.realtime.listener
    opened: list[Any] = []
    real_connect = listener._connect

    async def recording_connect() -> Any:
        connection = await real_connect()
        opened.append(connection)
        return connection

    listener._connect = recording_connect

    def listening(index: int) -> bool:
        return len(opened) > index and PERSONALIZATION_CHANNEL in opened[index]._listeners

    async def until(condition: Any) -> None:
        async with asyncio.timeout(15):
            while not condition():
                await asyncio.sleep(0.05)

    async with app.router.lifespan_context(app), _client(app) as client:
        await until(lambda: listening(0))
        call = await _open(app, client, owner)
        try:
            opened[0].terminate()
            await asyncio.sleep(0.3)  # la reconexión espera 1 s: el cambio cae en el hueco
            await _publish(test_db_env, owner_id, "warming", "warming")
            await _emit(test_db_env, owner_id, "warming", "warming")
            await until(lambda: listening(1))
            seen = [event for event, _ in await _drain(call, 3.0)]
            assert EVENT not in seen, f"se re-avisó tras reconectar: {seen}"
            rows = await _owner_rows(
                test_db_env, "SELECT published_state FROM personalization_readiness WHERE user_id = :u", u=owner_id
            )
            assert rows[0]["published_state"] == "warming"  # el cambio existe y el cliente no fue avisado
        finally:
            await call.disconnect()


# 5. Evento sin fila de readiness -------------------------------------------------------

LASTFM_URL = "/api/v1/me/integrations/lastfm"


async def _seed_link(settings: Settings, user_id: uuid.UUID, *, status: str = "linked", username: str = "Orig") -> None:
    await _owner_execute(
        settings,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext, "
        "session_key_key_version, status) VALUES (:u, :n, :k, :c, 1, :s)",
        {"u": user_id, "n": username, "k": username.lower(), "c": b"\x01sk-semilla", "s": status},
    )


async def _owner_purge(settings: Settings, user_id: uuid.UUID, published_after: tuple[str, str], *, unlink: bool) -> None:
    """El camino de producción (`purge_and_publish`) en una transacción del propietario."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            if unlink:
                await connection.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
            await purge_and_publish(connection, user_id, published_after, always_notify=unlink)
    finally:
        await engine.dispose()


async def _get_pair(client: Any, header: dict[str, str]) -> dict[str, str]:
    response = await client.get(LASTFM_URL, headers=header)
    assert response.status_code == 200, response.text
    key = response.json()["personalization"]
    return {"state": key["state"], "reason_code": key["reason_code"]}


async def test_desvincular_entrega_not_linked_aunque_se_borre_la_fila(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-unlink")
    stranger, stranger_id = await _account(test_db_env, "pz-unlink-b")
    await _seed_link(test_db_env, owner_id)
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    await _seed_readiness(test_db_env, stranger_id, published="warming", reason="warming")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        foreign = await _open(app, client, stranger)
        header = await _login(client, owner)
        try:
            await _owner_purge(test_db_env, owner_id, ("insufficient", "not_linked"), unlink=True)
            event = await call.next_block()
            assert event == (EVENT, {"state": "insufficient", "reason_code": "not_linked"})
            assert event[1] == await _get_pair(client, header)
            assert await _drain(foreign, 1.5) == []
        finally:
            await call.disconnect()
            await foreign.disconnect()


async def test_purga_por_gracia_con_vinculo_entrega_insufficient_signals(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-grace")
    await _seed_link(test_db_env, owner_id, status="auth_error")
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    # La gracia sólo purga a quien aún tiene algo de Last.fm: sin esta fila no habría nada que borrar.
    await _owner_execute(
        test_db_env,
        "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_outcome) "
        "VALUES (:u, 'recent', now(), 'ok')",
        {"u": owner_id},
    )
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        header = await _login(client, owner)
        engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            purger = PostgresSignalPurger(engine)
            future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=8)
            assert await purger.purge_expired(future) == 1
            # La purga avisa además `personalization.invalidated {all}`, y los dos
            # avisos van por canales distintos: el orden entre ellos no está garantizado.
            blocks = [await call.next_block(), await call.next_block()]
            assert ("personalization.invalidated", {"scope": "all", "mix_ids": []}) in blocks
            event = next(block for block in blocks if block[0] == EVENT)
            assert event == (EVENT, {"state": "insufficient", "reason_code": "insufficient_signals"})
            assert event[1] == await _get_pair(client, header)
        finally:
            await engine.dispose()
            await call.disconnect()


async def test_revincular_otra_cuenta_entrega_insufficient_signals(
    realtime_on: None, test_db_env: Settings
) -> None:
    owner, owner_id = await _account(test_db_env, "pz-relink")
    await _seed_link(test_db_env, owner_id, status="auth_error")
    await _seed_readiness(test_db_env, owner_id, published="warming", reason="warming")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        header = await _login(client, owner)
        try:
            await _owner_purge(test_db_env, owner_id, ("insufficient", "insufficient_signals"), unlink=False)
            event = await call.next_block()
            assert event == (EVENT, {"state": "insufficient", "reason_code": "insufficient_signals"})
            assert event[1] == await _get_pair(client, header)
        finally:
            await call.disconnect()


async def test_cf12_el_evento_con_fila_ready_se_traduce_como_get(realtime_on: None, test_db_env: Settings) -> None:
    """Con fila y vínculo el evento entrega lo mismo que `GET`: lo publicado como `ready`, tal cual."""
    owner, owner_id = await _account(test_db_env, "pz-ready")
    await _seed_link(test_db_env, owner_id)
    await _seed_readiness(test_db_env, owner_id, published="ready", reason="ready", engine="ready")
    app = create_app(settings=test_db_env)
    async with _running(app, test_db_env), _client(app) as client:
        call = await _open(app, client, owner)
        try:
            await _emit(test_db_env, owner_id, "ready", "ready")
            assert await call.next_block() == (EVENT, {"state": "ready", "reason_code": "ready"})
        finally:
            await call.disconnect()
