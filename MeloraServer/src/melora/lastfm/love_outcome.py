"""Qué pasa con una fila de la cola de love tras llamar a `track.love` / `track.unlove`.

Función pura: sin SQL, sin red, sin reloj. A diferencia de los scrobbles, aquí repetir es inocuo
(medido: love y unlove dan 200 con `{}` y son repetibles), así que `MAYBE_DELIVERED` y el 8
reintentan en vez de quedar sin confirmar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from melora.lastfm.scrobble_outcome import AUTH_PAUSE, NOT_SENT_DELAY, ProbeResult, backoff_delay
from melora.providers.lastfm_client import Delivery, LastFmError

_RETRY_WITH_BACKOFF = frozenset({8, 11, 16})
_SESSION_REVOKED = 9
_AUTH_FAILED = 4
_GATE_CODES = frozenset({26, 29, 10})
_SIGNATURE_INVALID = 13
_PRO_REQUIRED = 33


class LoveFate(StrEnum):
    DELIVERED = "delivered"  # se borra; con `unlove`, también `lastfm_love_sent`
    REQUEUE = "requeue"  # vuelve a `pending`
    REJECTED = "rejected"  # se borra; con `love`, también `lastfm_love_sent`
    EXHAUSTED = "exhausted"  # se borra; `lastfm_love_sent` se queda porque pudo llegar


@dataclass(frozen=True)
class LovePlan:
    fate: LoveFate
    attempts: int
    next_attempt_at: datetime | None = None
    mark_auth_error: bool = False
    gate_error_code: int | None = None
    needs_signature_probe: bool = False
    logged_error_code: int | None = None


def plan_love_outcome(
    error: LastFmError | None,
    *,
    attempts: int,
    now: datetime,
    max_attempts: int,
    jitter_fraction: float,
    probe: ProbeResult | None = None,
) -> LovePlan:
    """`error` es `None` si Last.fm contestó 200 sin `error`. `attempts` es el contador reclamado."""
    if error is None:
        return LovePlan(LoveFate.DELIVERED, attempts)
    code = error.error_code
    if code == _PRO_REQUIRED:
        # La clave necesita Pro: la fila se retiene, no se rechaza, y la puerta pasa a «Pro requerido».
        return _requeue(attempts, now + NOT_SENT_DELAY, code, gate_error_code=code)
    if error.delivery is Delivery.NOT_SENT:
        return _requeue(attempts, now + NOT_SENT_DELAY, code)
    if code is None:
        # Sin código legible: HTTP 400 es un rechazo; lo demás pudo llegar y repetir es inocuo.
        if error.delivery is Delivery.REJECTED:
            return LovePlan(LoveFate.REJECTED, attempts)
        return _retry_with_backoff(attempts, now, max_attempts, jitter_fraction, code)
    if code in _RETRY_WITH_BACKOFF:
        return _retry_with_backoff(attempts, now, max_attempts, jitter_fraction, code)
    if code == _SESSION_REVOKED:
        return _requeue(attempts, now + NOT_SENT_DELAY, code, mark_auth_error=True)
    if code == _AUTH_FAILED:
        return _requeue(attempts, now + AUTH_PAUSE, code)
    if code in _GATE_CODES:
        return _requeue(attempts, now + NOT_SENT_DELAY, code, gate_error_code=code)
    if code == _SIGNATURE_INVALID:
        return _plan_for_signature_error(attempts, now, probe)
    return LovePlan(LoveFate.REJECTED, attempts, logged_error_code=code)


def _plan_for_signature_error(attempts: int, now: datetime, probe: ProbeResult | None) -> LovePlan:
    if probe is None:
        return LovePlan(LoveFate.REQUEUE, attempts, needs_signature_probe=True, logged_error_code=_SIGNATURE_INVALID)
    if probe is ProbeResult.OK:
        return LovePlan(LoveFate.REJECTED, attempts, logged_error_code=_SIGNATURE_INVALID)
    gate_code = _SIGNATURE_INVALID if probe is ProbeResult.SIGNATURE_INVALID else None
    return _requeue(attempts, now + NOT_SENT_DELAY, _SIGNATURE_INVALID, gate_error_code=gate_code)


def _requeue(
    attempts: int,
    next_attempt_at: datetime,
    code: int | None,
    *,
    mark_auth_error: bool = False,
    gate_error_code: int | None = None,
) -> LovePlan:
    return LovePlan(
        LoveFate.REQUEUE,
        attempts,
        next_attempt_at,
        mark_auth_error=mark_auth_error,
        gate_error_code=gate_error_code,
        logged_error_code=code,
    )


def _retry_with_backoff(
    attempts: int, now: datetime, max_attempts: int, jitter_fraction: float, code: int | None
) -> LovePlan:
    attempts += 1
    if attempts >= max_attempts:
        return LovePlan(LoveFate.EXHAUSTED, attempts, logged_error_code=code)
    delay: timedelta = backoff_delay(attempts, jitter_fraction)
    return LovePlan(LoveFate.REQUEUE, attempts, now + delay, logged_error_code=code)
