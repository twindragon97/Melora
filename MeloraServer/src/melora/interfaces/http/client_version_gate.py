"""`426 client.too_old` (ADR-0011 §5): puerta de versión mínima de cliente.

Exime deliberadamente el handshake (`GET /api/v1/server`) y el liveness
(`GET /healthz`): un cliente demasiado antiguo tiene que poder leer el
handshake para enterarse de por qué se le rechaza en cualquier otra ruta; si
la puerta cubriera el handshake, ese cliente solo vería un error sin
explicación. En M2 no existe ninguna otra ruta real que esta puerta pueda
rechazar; se implementa y se prueba igual, contra una ruta montada solo en
los tests (`docs/specifications/m2-handshake.md` §2.5), porque fingir que
está probada y comprobarla de verdad en M3 sería el tipo de comprobación
decorativa que este proyecto ya ha pagado dos veces (ver AT-4).

**ASGI puro, no `BaseHTTPMiddleware`**: ver el docstring de
`response_headers.py` para el motivo (excepciones no controladas escapando
como `ExceptionGroup` con varios `BaseHTTPMiddleware` anidados).
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from melora.interfaces.http.problem_json import problem_response
from melora.platform.client_identity import CLIENT_HEADER_NAME, parse_client_header
from melora.platform.semver import is_client_version_too_old

# ADR-0011 §5: exactamente estas dos rutas, nunca más mientras solo exista
# `v1` (no hay ninguna otra ruta pública en M2 a la que pudiera aplicarse
# una tercera exención).
EXEMPT_PATHS = frozenset({"/api/v1/server", "/healthz"})


class ClientVersionGateMiddleware:
    """Rechaza con `426` a un cliente identificado por debajo de la versión mínima."""

    def __init__(self, app: ASGIApp, minimum_client_version: str) -> None:
        self.app = app
        self._minimum_client_version = minimum_client_version

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return

        identity = parse_client_header(Headers(scope=scope).get(CLIENT_HEADER_NAME))
        if identity is None:
            # Ausente o ilegible: se atiende sin concesión de compatibilidad
            # (ADR-0011 §1), pero tampoco se puede rechazar por una versión
            # que no se pudo leer.
            await self.app(scope, receive, send)
            return

        too_old = is_client_version_too_old(identity.version, self._minimum_client_version)
        if not too_old:
            # `too_old` es `None` (versión con forma no SemVer: mismo trato
            # que ausente) o `False` (versión igual o superior a la mínima).
            await self.app(scope, receive, send)
            return

        request_id = scope.get("state", {}).get("request_id")
        response = problem_response(
            status_code=426,
            title="Cliente desactualizado",
            code="client.too_old",
            detail=(
                "Esta versión del cliente ya no es compatible con este "
                f"servidor. Versión mínima requerida: {self._minimum_client_version}."
            ),
            request_id=request_id,
            extra={"minimum_client_version": self._minimum_client_version},
        )
        await response(scope, receive, send)
