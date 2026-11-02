"""Cálculo puro del disyuntor del presupuesto de fondo de YouTube Music (M23b S8, spec m23b §7.2)."""

from __future__ import annotations

from datetime import timedelta

BREAKER_BASE = timedelta(minutes=5)
BREAKER_MAX = timedelta(hours=6)
#: Con 6 h / 5 min = 72, la duplicación ya satura en la racha 7 (5 min * 2^7 = 640 min > 360 min).
#: Acotar el exponente evita calcular 2**racha con rachas enormes.
_MAX_EXPONENT = 16


def breaker_delay(streak: int, jitter_fraction: float) -> timedelta:
    """Cuánto queda abierto el disyuntor tras un `RateLimited`.

    `min(6 h, 5 min * 2**streak)` con `streak` = rachas anteriores (0 da 5 min), más un jitter de
    `jitter_fraction` (en [0, 1]) del retraso base, y el total vuelve a acotarse a 6 h: nunca se supera
    el tope, ni con jitter. `jitter_fraction` es parámetro para poder probarlo; quien llama lo sortea.
    """
    if streak < 0:
        raise ValueError("streak must be >= 0")
    if not 0.0 <= jitter_fraction <= 1.0:
        raise ValueError("jitter_fraction must be within [0, 1]")
    base = min(BREAKER_MAX, BREAKER_BASE * 2 ** min(streak, _MAX_EXPONENT))
    return min(BREAKER_MAX, base + base * jitter_fraction)
