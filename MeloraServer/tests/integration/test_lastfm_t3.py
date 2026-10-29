"""M21 T3 (spec `m21-lastfm-link.md` §5): el *callback* público de Last.fm por HTTP real.

Reutiliza la pila de `test_lastfm_t2` (`create_app` real contra `melora_ci`, doble del cliente de
Last.fm). El trabajo del callback corre como tarea posterior a la respuesta; con `ASGITransport` esa
tarea termina antes de que `client.get` devuelva, así que se puede comprobar el efecto al volver.
"""

from __future__ import annotations

import hashlib
import logging

import pytest
from sqlalchemy import text

from tests.integration.test_lastfm_t2 import FakeGateway, Stack, _migrated, stack  # noqa: F401

CALLBACK = "/api/v1/integrations/lastfm/callback"
PAGE_HEADERS = ("cache-control", "referrer-policy", "content-security-policy", "content-type")
# Los `RateLimit-*` cuentan las peticiones restantes y cambian a propósito en cada respuesta.
VOLATILE_HEADER_PREFIXES = ("ratelimit-", "x-request-id", "date", "content-length")


def _stable_headers(response) -> dict[str, str]:
    return {
        name: value
        for name, value in response.headers.items()
        if not name.lower().startswith(VOLATILE_HEADER_PREFIXES)
    }


async def _expire_pending(stack: Stack, user_id) -> None:
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link_pending SET expires_at = now() - interval '1 hour' WHERE user_id = :u"),
            {"u": user_id},
        )


async def test_los_cinco_casos_devuelven_la_misma_pagina(stack: Stack) -> None:
    live_user, _ = await stack.login()
    await stack.seed_pending(live_user, token="tokVivo1")
    expired_user, _ = await stack.login()
    await stack.seed_pending(expired_user, token="tokCaducado1")
    await _expire_pending(stack, expired_user)

    responses = {
        "sin_token": await stack.client.get(CALLBACK),
        "desconocido": await stack.client.get(CALLBACK, params={"token": "tokDesconocido1"}),
        "vivo": await stack.client.get(CALLBACK, params={"token": "tokVivo1"}),
        "consumido": await stack.client.get(CALLBACK, params={"token": "tokVivo1"}),
        "caducado": await stack.client.get(CALLBACK, params={"token": "tokCaducado1"}),
    }

    reference = responses["sin_token"]
    assert reference.status_code == 200
    for name in PAGE_HEADERS[:3]:
        assert reference.headers[name]
    assert reference.headers["cache-control"] == "no-store"
    assert reference.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in reference.headers["content-security-policy"]
    for name, response in responses.items():
        assert response.status_code == 200, name
        assert response.content == reference.content, name
        assert _stable_headers(response) == _stable_headers(reference), name


async def test_consume_el_token_una_vez_y_deja_el_vinculo_cifrado(stack: Stack) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokUnaVez1")

    first = await stack.client.get(CALLBACK, params={"token": "tokUnaVez1"})
    second = await stack.client.get(CALLBACK, params={"token": "tokUnaVez1"})

    assert first.status_code == second.status_code == 200
    assert stack.gateway.session_calls == ["tokUnaVez1"]
    row = await stack.one(
        "SELECT status, lastfm_username, session_key_ciphertext FROM lastfm_link WHERE user_id = :u",
        u=user_id,
    )
    assert row is not None and row["status"] == "linked"
    assert row["lastfm_username"] == "Doble"
    assert bytes(row["session_key_ciphertext"]) != b"sk-doble"
    assert b"sk-doble" not in bytes(row["session_key_ciphertext"])
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u AND token_hash = :h",
                             u=user_id, h=hashlib.sha256(b"tokUnaVez1").digest()) == 0


async def test_el_token_no_aparece_en_los_registros(stack: Stack, caplog: pytest.LogCaptureFixture) -> None:
    user_id, _ = await stack.login()
    secret_live = "TOKSECRETOVIVO9z"
    secret_unknown = "TOKSECRETODESCONOCIDO8y"
    await stack.seed_pending(user_id, token=secret_live)
    caplog.set_level(logging.DEBUG)  # raíz: todos los loggers

    await stack.client.get(CALLBACK, params={"token": secret_live})
    await stack.client.get(CALLBACK, params={"token": secret_unknown})
    # Camino de error: una excepción inesperada que arrastra el token en su mensaje.
    failing_user, _ = await stack.login()
    secret_failing = "TOKSECRETOFALLO7x"
    await stack.seed_pending(failing_user, token=secret_failing)
    stack.gateway.error = RuntimeError(secret_failing)
    await stack.client.get(CALLBACK, params={"token": secret_failing})

    assert caplog.records
    # `httpx`/`httpcore` registran la URL del lado del cliente de pruebas, no de la app.
    app_records = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    for record in app_records:
        rendered = " ".join(
            [record.getMessage(), str(record.args), record.exc_text or "", str(record.__dict__.get("url", ""))]
        )
        assert secret_live not in rendered, record.name
        assert secret_unknown not in rendered, record.name
        assert secret_failing not in rendered, record.name
    assert any(r.name.endswith("lastfm_callback") for r in app_records), "el camino de error no se ejerció"
    # El access log de Uvicorn no pasa por `ASGITransport`: aquí sólo se prueba lo que registra la app.


async def test_limite_de_20_por_minuto_corta_la_21_sin_procesar(stack: Stack) -> None:
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokLimite1")

    for _ in range(20):
        assert (await stack.client.get(CALLBACK)).status_code == 200
    limited = await stack.client.get(CALLBACK, params={"token": "tokLimite1"})

    assert limited.status_code == 429
    assert stack.gateway.session_calls == []
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0
