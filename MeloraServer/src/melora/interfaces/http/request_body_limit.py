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

from collections.abc import Mapping
from dataclasses import dataclass

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from melora.interfaces.http.problem_json import problem_response

DEFAULT_MAX_REQUEST_BODY_BYTES = 64 * 1024


_BODYLESS_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "DELETE"})


@dataclass(frozen=True, slots=True)
class RaisedRouteLimit:
    """Tope de una ruta exacta que **sube** el global (M24a-1b S4: la foto de perfil, 2 MiB).

    `code` es el que lleva el `413`, para que el cliente distinga «avatar demasiado grande» de un
    cuerpo cualquiera demasiado grande.
    """

    limit_bytes: int
    code: str


class RequestBodyLimitMiddleware:
    """`route_limits` baja el tope para las escrituras bajo un prefijo de ruta
    (M9: 8 KiB en `/api/v1/me/playlists`). Nunca lo sube por encima del global.

    `raised_limits` es la única vía para subirlo, y sólo para una ruta exacta y un método."""

    def __init__(
        self,
        app: ASGIApp,
        max_body_bytes: int,
        route_limits: Mapping[str, int] | None = None,
        raised_limits: Mapping[tuple[str, str], RaisedRouteLimit] | None = None,
    ) -> None:
        self.app = app
        self._max_body_bytes = max_body_bytes
        self._route_limits = dict(route_limits or {})
        self._raised_limits = dict(raised_limits or {})

    def _raised_for(self, scope: Scope) -> RaisedRouteLimit | None:
        return self._raised_limits.get((scope["method"], scope["path"]))

    def _limit_for(self, scope: Scope) -> int:
        if scope["method"] in _BODYLESS_METHODS:
            return self._max_body_bytes
        raised = self._raised_for(scope)
        if raised is not None:
            return raised.limit_bytes
        path = scope["path"]
        limit = self._max_body_bytes
        for prefix, prefix_limit in self._route_limits.items():
            if path == prefix or path.startswith(prefix + "/"):
                limit = min(limit, prefix_limit)
        return limit

    def _too_large_response(self, scope: Scope, limit: int):
        raised = self._raised_for(scope)
        return problem_response(
            status_code=413,
            title="Cuerpo demasiado grande",
            code="request.body_too_large" if raised is None else raised.code,
            detail=f"El cuerpo de la petición supera el máximo de {limit} bytes.",
            request_id=scope.get("state", {}).get("request_id"),
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit_for(scope)
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isascii() and declared.isdigit():
            if int(declared) > limit:
                await self._too_large_response(scope, limit)(scope, receive, send)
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
                if received_bytes > limit and not response_started:
                    rejected = True
                    await self._too_large_response(scope, limit)(scope, receive, send)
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
