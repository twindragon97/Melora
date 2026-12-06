"""Límite de peticiones en memoria del proceso, por IP y por ruta (ADR-0011 §2.3 y §6).

**Limitación conocida**, documentada también en
`docs/specifications/m2-handshake.md` §5: el contador vive en la memoria de
un único proceso `api`. No hay varias instancias hoy, así que un almacén
compartido (Redis u otro) sería complejidad sin problema que resolver
todavía; cuando la haya, cambia la implementación y no el contrato.

**No lee `X-Forwarded-For` por sí mismo.** La IP se toma de `scope["client"]`.
Quién lo rellena depende del despliegue y lo decide `MELORA_TRUSTED_PROXIES`
en `entrypoints/api_entrypoint.py`:

- **Sin la variable** (`proxy_headers=False` explícito) `scope["client"]` es la
  conexión TCP tal cual. Detrás de un proxy inverso eso cuenta la IP del
  proxy, así que todos los clientes comparten cupo. Es deliberado: confiar en
  la cabecera sin configuración explícita permitiría a cualquiera falsear su
  IP y esquivar el límite.
- **Con la variable**, el `ProxyHeadersMiddleware` de Uvicorn, que va por fuera
  de esta aplicación, reescribe `scope["client"]` con la IP más a la derecha
  que no sea de confianza cuando el origen de la conexión sí lo es. Este módulo
  recibe entonces la IP real sin tocar la cabecera. Si ese elemento no es una
  IP, Uvicorn lo entrega tal cual: `_rate_limit_key_host` lo trata como clave
  literal, es decir, como un cubo propio, sin excepción.

Si el proxy de confianza reenvía la cabecera del cliente sin añadir la suya,
quien controle el último elemento elige su propio cubo y esquiva el límite:
el proxy debe añadir siempre la IP que ve.

La IP completa no se persiste: en base no se guarda y vive solo en las claves de
`_windows`, en memoria del proceso. El log de acceso de Uvicorn lleva solo la red
del cliente (/24 en IPv4, /48 en IPv6), nunca la IP entera.

Ventana fija, no deslizante: más simple de razonar y de implementar, y el
error que comete en el borde de la ventana (permitir una ráfaga doble justo
al cambiar de minuto) es aceptable para un límite anti-abuso, no una
garantía exacta de facturación.

**Purga y tope duro de memoria** (revisión de seguridad de M2, A2): sin
esto, `_windows` no purgaba nunca y una IP nueva por petición —o un `/64`
IPv6, que son ilimitados en la práctica— hacía crecer el diccionario sin
límite (medido: 200 000 IPs -> 200 000 entradas, +47,4 MiB) mientras esas
mismas peticiones, al no repetir IP, nunca se limitaban. Dos mecanismos
independientes, porque cada uno cierra un hueco que el otro no cierra:

1. **Purga de ventanas caducadas**, disparada como mucho una vez por
   `_WINDOW_SECONDS` (no en cada petición: recorrer todo el diccionario en
   cada una sería el mismo problema en tiempo de CPU en vez de en memoria).
   Cierra el crecimiento por clientes reales dispersos en el tiempo.
2. **Tope duro de entradas** (`_MAX_WINDOW_ENTRIES`) con expulsión de la
   entrada usada hace más tiempo (`OrderedDict`, `move_to_end` en cada
   acierto). Cierra el caso que la purga no puede cerrar: muchas IPs nuevas
   *dentro* de la misma ventana de 60 s, ninguna de ellas caducada todavía.

**Un `/64` IPv6 se trata como una sola clave** (`_rate_limit_key_host`): una
asignación doméstica de un `/64` completo —lo habitual en un ISP— tiene
2^64 direcciones disponibles para un solo cliente, así que sin este
agrupamiento el tope duro y la propia noción de "límite por IP" no
significan nada frente a IPv6.

**ASGI puro, no `BaseHTTPMiddleware`**: ver el docstring de
`response_headers.py` para el motivo (excepciones no controladas escapando
como `ExceptionGroup` con varios `BaseHTTPMiddleware` anidados).
"""

from __future__ import annotations

import ipaddress
import math
import time
from collections import OrderedDict
from dataclasses import dataclass

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from melora.interfaces.http.problem_json import problem_response

RATE_LIMIT_LIMIT_HEADER = "RateLimit-Limit"
RATE_LIMIT_REMAINING_HEADER = "RateLimit-Remaining"
RATE_LIMIT_RESET_HEADER = "RateLimit-Reset"
RETRY_AFTER_HEADER = "Retry-After"

_WINDOW_SECONDS = 60.0

# Con ~250 bytes/entrada (medido en la auditoría de seguridad de M2), 100 000
# entradas son ~24 MiB en el peor caso: acotado y muy por encima de lo que
# genera tráfico legítimo en un despliegue de un solo self-hoster.
_MAX_WINDOW_ENTRIES = 100_000

# Prefijo IPv6 tratado como una sola dirección a efectos de límite: es el
# tamaño de asignación habitual de un ISP a un solo cliente doméstico
# (RFC 6177), así que agrupar por debajo de esto sería agrupar por cliente
# real y no por dirección, y agrupar por encima juntaría clientes distintos.
_IPV6_RATE_LIMIT_PREFIX = 64


def _rate_limit_key_host(client_host: str) -> str:
    """La propia cadena para IPv4 o direcciones ilegibles; el `/64` para IPv6.

    `client_host` puede ser `"unknown"` (sin `scope["client"]`, ver más
    abajo) o cualquier cosa que un cliente de pruebas ponga en el `scope`:
    `ipaddress.ip_address` levanta `ValueError` para eso, y el resultado es
    tratarlo como una clave literal, igual que antes de este cambio.
    """
    try:
        address = ipaddress.ip_address(client_host)
    except ValueError:
        return client_host
    if isinstance(address, ipaddress.IPv6Address):
        network = ipaddress.ip_network(f"{address}/{_IPV6_RATE_LIMIT_PREFIX}", strict=False)
        return str(network.network_address)
    return client_host


def client_rate_limit_key(scope: Scope) -> str:
    """Clave de límite por cliente de un `scope`: la misma que usa `RateLimitMiddleware`."""
    client = scope.get("client")
    return _rate_limit_key_host(client[0]) if client else "unknown"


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
        self._windows: OrderedDict[tuple[str, str, str], _FixedWindow] = OrderedDict()
        self._last_purge_at: float | None = None

    def _purge_expired_windows(self, now: float) -> None:
        """Quita las ventanas caducadas; deja intactas las que siguen vivas.

        No es una comprobación puntual barata (recorre todo `_windows`), así
        que quien llama la limita a como mucho una vez por `_WINDOW_SECONDS`.
        """
        expired_keys = [
            key
            for key, window in self._windows.items()
            if now - window.window_start >= _WINDOW_SECONDS
        ]
        for key in expired_keys:
            del self._windows[key]

    def _evict_oldest_until_within_capacity(self) -> None:
        while len(self._windows) > _MAX_WINDOW_ENTRIES:
            self._windows.popitem(last=False)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rule = self._rules.get((scope["method"], scope["path"]))
        if rule is None:
            await self.app(scope, receive, send)
            return

        client_host = client_rate_limit_key(scope)
        window_key = (rule.method, rule.path, client_host)
        now = time.monotonic()

        if self._last_purge_at is None or now - self._last_purge_at >= _WINDOW_SECONDS:
            self._purge_expired_windows(now)
            self._last_purge_at = now

        window = self._windows.get(window_key)
        if window is None:
            window = _FixedWindow(now)
            self._windows[window_key] = window
        else:
            self._windows.move_to_end(window_key)
        self._evict_oldest_until_within_capacity()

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
                retry_after_s=reset_seconds,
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
