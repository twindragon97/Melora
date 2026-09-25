"""`ResponseHeadersMiddleware`: quién elige `X-Request-Id` (A5).

Revisión de seguridad de M2, A5: antes, un `X-Request-Id` entrante
aceptable se reflejaba tal cual en la respuesta, así que quien llama
elegía el identificador que correlaciona sus propias peticiones con el
log -- nada le impedía repetir el mismo valor en miles de peticiones
distintas. Estas pruebas ejercitan la clase directamente (sin
`create_app()` ni HTTP real) porque lo que hay que demostrar es el estado
interno de `scope["state"]`, no solo la cabecera de la respuesta HTTP
(que ya cubre `tests/integration/test_handshake.py`).
"""

from __future__ import annotations

from typing import Any

from melora.interfaces.http.response_headers import ResponseHeadersMiddleware


async def _dummy_app(scope: dict, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _scope(incoming_request_id: str | None) -> dict:
    headers = [] if incoming_request_id is None else [
        (b"x-request-id", incoming_request_id.encode("latin-1"))
    ]
    return {"type": "http", "headers": headers}


async def _run(middleware: ResponseHeadersMiddleware, scope: dict) -> dict:
    async def receive() -> dict:
        return {"type": "http.request"}

    async def send(_message: dict) -> None:
        return None

    await middleware(scope, receive, send)
    return scope


async def test_request_id_is_always_generated_even_when_the_caller_sends_one() -> None:
    middleware = ResponseHeadersMiddleware(app=_dummy_app)
    scope = await _run(middleware, _scope("caller-chosen-value"))

    assert scope["state"]["request_id"] != "caller-chosen-value"


async def test_two_requests_with_the_same_incoming_id_get_different_server_ids() -> None:
    middleware = ResponseHeadersMiddleware(app=_dummy_app)
    first = await _run(middleware, _scope("repeated"))
    second = await _run(middleware, _scope("repeated"))

    assert first["state"]["request_id"] != second["state"]["request_id"]


async def test_acceptable_incoming_id_is_recorded_separately_as_client_request_id() -> None:
    middleware = ResponseHeadersMiddleware(app=_dummy_app)
    scope = await _run(middleware, _scope("caller-chosen-value"))

    assert scope["state"]["client_request_id"] == "caller-chosen-value"
    # Nunca sustituye al generado por el servidor.
    assert scope["state"]["request_id"] != scope["state"]["client_request_id"]


async def test_unacceptable_incoming_id_is_not_recorded() -> None:
    middleware = ResponseHeadersMiddleware(app=_dummy_app)
    scope = await _run(middleware, _scope("bad\x01value"))

    assert "client_request_id" not in scope["state"]


async def test_missing_incoming_id_is_not_recorded() -> None:
    middleware = ResponseHeadersMiddleware(app=_dummy_app)
    scope = await _run(middleware, _scope(None))

    assert "client_request_id" not in scope["state"]
    assert scope["state"]["request_id"]
