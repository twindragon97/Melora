"""`413` para cuerpos de petición por encima del tope (hallazgo H3, M7).

FastAPI lee y parsea el cuerpo **antes** de resolver las dependencias, o sea
antes de `require_session`: sin tope, un anónimo podía mandar cientos de MB a
cualquier ruta con cuerpo y se guardaban en memoria antes del `401`. Este
middleware corta antes de que la aplicación lea nada:

1. `Content-Length` por encima del tope: `413` sin leer el cuerpo.
2. Sin `Content-Length` (troceado) o con uno que miente: se cuentan los bytes
   que entrega `receive`, y en cuanto se supera el tope se responde `413` desde
   ahí. Se responde en `receive` y no con una excepción porque FastAPI
   convierte cualquier excepción al leer el cuerpo en un `400`.

ASGI puro, por el mismo motivo que `response_headers.py`. Va por dentro de
`ResponseHeadersMiddleware` para que el `413` lleve `request_id`.
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from melora.interfaces.http.problem_json import problem_response

DEFAULT_MAX_REQUEST_BODY_BYTES = 64 * 1024


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self._max_body_bytes = max_body_bytes

    def _too_large_response(self, scope: Scope):
        return problem_response(
            status_code=413,
            title="Cuerpo demasiado grande",
            code="request.body_too_large",
            detail=f"El cuerpo de la petición supera el máximo de {self._max_body_bytes} bytes.",
            request_id=scope.get("state", {}).get("request_id"),
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isascii() and declared.isdigit():
            if int(declared) > self._max_body_bytes:
                await self._too_large_response(scope)(scope, receive, send)
                return

        received_bytes = 0
        rejected = False
        response_started = False

        async def counting_receive() -> Message:
            nonlocal received_bytes, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self._max_body_bytes and not response_started:
                    rejected = True
                    await self._too_large_response(scope)(scope, receive, send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if rejected:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, counting_receive, guarded_send)
