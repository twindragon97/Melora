"""Límite de 60/min por sesión en `POST /api/v1/auth/refresh` (M4 §7.2).

ADR-0011 §6 fija el límite del endpoint en 60/min **por sesión**; la clave
del contador es el prefijo `session_id` (sin guiones) de la cadena
presentada (§4.1), porque hace falta saber de qué sesión se trata **antes**
de validar el hash completo -- el propio motivo por el que el `session_id`
viaja en claro en el prefijo. Manipular el prefijo no autentica nada (el
hash de la cadena completa no coincidiría con ningún `refresh_token`), así
que esta clave es solo de conteo, nunca de autorización.

Es un límite **distinto** del que aplica `RateLimitMiddleware` (`rate_limit.py`)
para el 60/min por IP que la propia especificación añade en el mismo §7.2:
ese va por IP de conexión, sobre el `scope` ASGI, antes de leer el cuerpo;
este va por sesión, y su clave solo se conoce tras parsear el cuerpo, así
que vive en la capa de ruta (`routes/refresh.py`), no en un middleware ASGI
genérico. Misma técnica de ventana fija que `rate_limit.py` (purga periódica
+ tope duro de entradas): ver ese módulo para el razonamiento completo, que
no se repite aquí.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict

_WINDOW_SECONDS = 60.0
_DEFAULT_LIMIT_PER_MINUTE = 60

# Mismo orden de magnitud que `rate_limit.py:_MAX_WINDOW_ENTRIES` y mismo
# motivo: acotar la memoria de un proceso de un solo self-hoster frente a un
# número de sesiones (o de prefijos manipulados) sin límite natural.
_MAX_TRACKED_SESSIONS = 100_000


class _FixedWindow:
    """Cuenta de peticiones de una clave en una ventana fija de 60 s."""

    __slots__ = ("window_start", "count", "window_seconds")

    def __init__(self, now: float, window_seconds: float) -> None:
        self.window_start = now
        self.count = 0
        self.window_seconds = window_seconds

    def hit(self, now: float) -> int:
        if now - self.window_start >= self.window_seconds:
            self.window_start = now
            self.count = 0
        self.count += 1
        return self.count

    def seconds_until_reset(self, now: float) -> float:
        return max(0.0, self.window_seconds - (now - self.window_start))


class RefreshSessionRateLimiter:
    """60/min por `session_key` (el prefijo de la cadena presentada).

    Una instancia por proceso `api`, construida una sola vez en `create_app()`
    y compartida por toda petición a `/auth/refresh` -- igual que
    `RateLimitMiddleware`, el límite solo es real si todas las peticiones
    cuentan sobre el mismo estado.
    """

    def __init__(
        self,
        *,
        limit_per_minute: int = _DEFAULT_LIMIT_PER_MINUTE,
        window_seconds: float = _WINDOW_SECONDS,
    ) -> None:
        """`limit_per_minute` es el tope por ventana; el nombre se conserva para los usos existentes,
        y con `window_seconds` distinto de 60 es el tope por esa ventana."""
        self._limit_per_minute = limit_per_minute
        self._window_seconds = window_seconds
        self._windows: OrderedDict[str, _FixedWindow] = OrderedDict()
        self._last_purge_at: float | None = None

    def _purge_expired_windows(self, now: float) -> None:
        expired_keys = [
            key
            for key, window in self._windows.items()
            if now - window.window_start >= self._window_seconds
        ]
        for key in expired_keys:
            del self._windows[key]

    def _evict_oldest_until_within_capacity(self) -> None:
        while len(self._windows) > _MAX_TRACKED_SESSIONS:
            self._windows.popitem(last=False)

    def hit(self, session_key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Registra una petición para `session_key`.

        Devuelve `(allowed, retry_after_seconds)`: `allowed` es `False` en
        cuanto la cuenta supera el límite dentro de la ventana en curso;
        `retry_after_seconds` es siempre un entero positivo, para usar
        directamente como `Retry-After`.
        """
        now = time.monotonic() if now is None else now

        if self._last_purge_at is None or now - self._last_purge_at >= self._window_seconds:
            self._purge_expired_windows(now)
            self._last_purge_at = now

        window = self._windows.get(session_key)
        if window is None:
            window = _FixedWindow(now, self._window_seconds)
            self._windows[session_key] = window
        else:
            self._windows.move_to_end(session_key)
        self._evict_oldest_until_within_capacity()

        count = window.hit(now)
        retry_after_seconds = math.ceil(window.seconds_until_reset(now)) or 1
        return count <= self._limit_per_minute, retry_after_seconds
