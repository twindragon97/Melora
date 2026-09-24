"""Límite de peticiones en memoria del proceso, por IP y por ruta (ADR-0011 §2.3 y §6).

**Limitación conocida**, documentada también en
`docs/specifications/m2-handshake.md` §5: el contador vive en la memoria de
un único proceso `api`. No hay varias instancias hoy, así que un almacén
compartido (Redis u otro) sería complejidad sin problema que resolver
todavía; cuando la haya, cambia la implementación y no el contrato.

**No lee `X-Forwarded-For`.** La IP se toma de `scope["client"]`, es decir,
de la conexión TCP. Detrás de un proxy inverso mal configurado eso cuenta la
IP del proxy, no la del cliente real; es una decisión deliberada (§2.3 de la
especificación de M2), no un olvido: confiar en esa cabecera sin
configuración explícita del despliegue permitiría a cualquiera falsear su IP
y esquivar el límite.

Ventana fija, no deslizante: más simple de razonar y de implementar, y el
error que comete en el borde de la ventana (permitir una ráfaga doble justo
al cambiar de minuto) es aceptable para un límite anti-abuso, no una
garantía exacta de facturación.

**ASGI puro, no `BaseHTTPMiddleware`**: ver el docstring de
`response_headers.py` para el motivo (excepciones no controladas escapando
como `ExceptionGroup` con varios `BaseHTTPMiddleware` anidados).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from melora.interfaces.http.problem_json import problem_response

RATE_LIMIT_LIMIT_HEADER = "RateLimit-Limit"
RATE_LIMIT_REMAINING_HEADER = "RateLimit-Remaining"
RATE_LIMIT_RESET_HEADER = "RateLimit-Reset"
RETRY_AFTER_HEADER = "Retry-After"

_WINDOW_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """Un límite de peticiones para un método y una ruta exactos."""

    method: str
    path: str
    limit_per_minute: int


class _FixedWindow:
    """Cuenta de peticiones de una IP en una ventana fija de 60 s que se reinicia sola."""

    __slots__ = ("window_start", "count")

    def __init__(self, now: float) -> None:
        self.window_start = now
        self.count = 0

    def hit(self, now: float) -> int:
        if now - self.window_start >= _WINDOW_SECONDS:
            self.window_start = now
            self.count = 0
        self.count += 1
        return self.count

    def seconds_until_reset(self, now: float) -> float:
        return max(0.0, _WINDOW_SECONDS - (now - self.window_start))


class RateLimitMiddleware:
    """Aplica cada `RateLimitRule` por IP; las rutas sin regla pasan sin tocar."""

    def __init__(self, app: ASGIApp, rules: tuple[RateLimitRule, ...]) -> None:
        self.app = app
        self._rules = {(rule.method, rule.path): rule for rule in rules}
        self._windows: dict[tuple[str, str, str], _FixedWindow] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rule = self._rules.get((scope["method"], scope["path"]))
        if rule is None:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        client_host = client[0] if client else "unknown"
        window_key = (rule.method, rule.path, client_host)
        now = time.monotonic()
        window = self._windows.setdefault(window_key, _FixedWindow(now))
        count = window.hit(now)
        remaining = max(0, rule.limit_per_minute - count)
        reset_seconds = math.ceil(window.seconds_until_reset(now)) or 1

        if count > rule.limit_per_minute:
            request_id = scope.get("state", {}).get("request_id")
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Se ha superado el límite de peticiones para esta ruta.",
                request_id=request_id,
            )
            response.headers[RETRY_AFTER_HEADER] = str(reset_seconds)
            response.headers[RATE_LIMIT_LIMIT_HEADER] = str(rule.limit_per_minute)
            response.headers[RATE_LIMIT_REMAINING_HEADER] = str(remaining)
            response.headers[RATE_LIMIT_RESET_HEADER] = str(reset_seconds)
            await response(scope, receive, send)
            return

        async def send_with_rate_limit_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[RATE_LIMIT_LIMIT_HEADER] = str(rule.limit_per_minute)
                headers[RATE_LIMIT_REMAINING_HEADER] = str(remaining)
                headers[RATE_LIMIT_RESET_HEADER] = str(reset_seconds)
            await send(message)

        await self.app(scope, receive, send_with_rate_limit_headers)
