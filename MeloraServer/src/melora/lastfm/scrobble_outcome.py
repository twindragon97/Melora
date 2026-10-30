"""Qué pasa con cada fila del outbox tras llamar a `track.scrobble` (spec M22 §5, ADR-0034 §5-6).

Funciones puras: sin SQL, sin red, sin reloj. Devuelven un plan declarativo que aplica S6b.
`ignored_code` (dentro de un `ok`) y `error_code` (cuerpo `{"error": N}`) son cosas distintas y
no comparten mapa: un `ignored_code` 5 es límite diario, un `error_code` 5 es `dropped(rejected)`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    ScrobbleResult,
    ScrobbleStatus,
)

NOT_SENT_DELAY = timedelta(seconds=60)
BACKOFF_BASE = timedelta(seconds=60)
BACKOFF_CAP = timedelta(hours=1)
AUTH_PAUSE = timedelta(hours=1)
MAX_JITTER_FRACTION = 0.2

_RETRY_WITH_BACKOFF = frozenset({11, 16})
_SESSION_REVOKED = 9
_AUTH_FAILED = 4
_GATE_CODES = frozenset({26, 29, 10})
_SIGNATURE_INVALID = 13
_BACKOFF_EXPONENT_LIMIT = 20  # evita 2**n enorme; 60 s * 2**20 ya supera con mucho el tope


class OutboxState(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    IGNORED = "ignored"
    DROPPED = "dropped"
    UNCONFIRMED = "unconfirmed"


class DropReason(StrEnum):
    REJECTED = "rejected"
    RETRIES_EXHAUSTED = "retries_exhausted"


class ProbeResult(StrEnum):
    """Resultado de la sonda `auth.getToken` tras un 13 (DM-13)."""

    OK = "ok"
    SIGNATURE_INVALID = "signature_invalid"  # la sonda también dio 13
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class BatchRow:
    """Una fila reclamada. `timestamp` es la cadena enviada, con la que se casa la respuesta."""

    row_id: uuid.UUID
    timestamp: str
    attempts: int


@dataclass(frozen=True)
class RowPlan:
    row_id: uuid.UUID
    state: OutboxState
    attempts: int
    next_attempt_at: datetime | None = None
    ignored_code: int | None = None
    drop_reason: DropReason | None = None


@dataclass(frozen=True)
class BatchPlan:
    rows: tuple[RowPlan, ...]
    # Todas las `pending` del usuario esperan hasta aquí (4: 1 h; `ignored_code` 5: 00:00 UTC).
    pause_pending_until: datetime | None = None
    # Error 13 sin sonda todavía: `rows` va vacío y S6b debe sondear y volver a llamar con el resultado.
    needs_signature_probe: bool = False
    # Sólo el 9. El 4 no marca (M14 sin medir); marcarlo es de S8.
    mark_auth_error: bool = False
    # 26, 29, 10, o 13 con la sonda también en 13: señal para la puerta.
    gate_error_code: int | None = None
    # Para el registro, nunca nombres ni cuerpo.
    logged_error_code: int | None = None
    logged_ignored_codes: tuple[int, ...] = ()


def next_utc_midnight(now: datetime) -> datetime:
    utc_now = now.astimezone(UTC)
    return datetime(utc_now.year, utc_now.month, utc_now.day, tzinfo=UTC) + timedelta(days=1)


def backoff_delay(attempts: int, jitter_fraction: float) -> timedelta:
    """`min(1 h, 60 s * 2^(attempts-1))` más hasta un 20 % de *jitter* (DM-7).

    `attempts` es el contador ya incrementado: el primer fallo espera 60 s. El *jitter* se aplica
    tras el tope, así que la espera puede llegar a 1 h 12 min.
    """
    if not 0.0 <= jitter_fraction <= MAX_JITTER_FRACTION:
        raise ValueError("jitter_fraction fuera de [0, 0.2]")
    exponent = min(max(attempts - 1, 0), _BACKOFF_EXPONENT_LIMIT)
    return min(BACKOFF_CAP, BACKOFF_BASE * 2**exponent) * (1 + jitter_fraction)


def plan_scrobble_outcome(
    rows: tuple[BatchRow, ...],
    response: list[ScrobbleResult] | LastFmError,
    *,
    now: datetime,
    scrobble_max_attempts: int,
    jitter_fraction: float,
    probe: ProbeResult | None = None,
) -> BatchPlan:
    """`response` son los resultados que ya devolvió `LastFmClient.scrobble` (un solo parseo, con
    `parse_scrobble_response`), o la `LastFmError` de la llamada."""
    if now.tzinfo is None:
        raise ValueError("now debe llevar zona horaria")
    if not rows:
        return BatchPlan(rows=())
    if isinstance(response, LastFmError):
        return _plan_for_error(rows, response, now, scrobble_max_attempts, jitter_fraction, probe)
    return _plan_for_results(rows, response, now)


def _plan_for_results(rows: tuple[BatchRow, ...], results: list[ScrobbleResult], now: datetime) -> BatchPlan:
    by_timestamp: dict[str, list[ScrobbleResult]] = {}
    for result in results:
        by_timestamp.setdefault(result.timestamp, []).append(result)

    midnight = next_utc_midnight(now)
    row_plans: list[RowPlan] = []
    ignored_codes: list[int] = []
    daily_limit_hit = False
    for row in rows:
        matches = by_timestamp.get(row.timestamp, [])
        result = matches[0] if len(matches) == 1 else None
        if result is None or result.status is ScrobbleStatus.UNCONFIRMED:
            row_plans.append(RowPlan(row.row_id, OutboxState.UNCONFIRMED, row.attempts))
        elif result.status is ScrobbleStatus.ACCEPTED:
            row_plans.append(RowPlan(row.row_id, OutboxState.ACCEPTED, row.attempts, ignored_code=0))
        elif result.status is ScrobbleStatus.DAILY_LIMIT:
            daily_limit_hit = True
            ignored_codes.append(_required_code(result))
            row_plans.append(RowPlan(row.row_id, OutboxState.PENDING, row.attempts, next_attempt_at=midnight))
        else:
            code = _required_code(result)
            ignored_codes.append(code)
            row_plans.append(RowPlan(row.row_id, OutboxState.IGNORED, row.attempts, ignored_code=code))
    return BatchPlan(
        rows=tuple(row_plans),
        pause_pending_until=midnight if daily_limit_hit else None,
        logged_ignored_codes=tuple(ignored_codes),
    )


def _required_code(result: ScrobbleResult) -> int:
    if result.ignored_code is None:
        raise ValueError("el parser devolvió ignored/daily_limit sin ignored_code")
    return result.ignored_code


def _plan_for_error(
    rows: tuple[BatchRow, ...],
    error: LastFmError,
    now: datetime,
    max_attempts: int,
    jitter_fraction: float,
    probe: ProbeResult | None,
) -> BatchPlan:
    code = error.error_code
    # Ninguna transición lleva de MAYBE_DELIVERED a pending: pudo llegar, y reenviar duplica.
    if error.delivery is Delivery.MAYBE_DELIVERED:
        return BatchPlan(
            rows=tuple(RowPlan(row.row_id, OutboxState.UNCONFIRMED, row.attempts) for row in rows),
            logged_error_code=code,
        )
    if error.delivery is Delivery.NOT_SENT:
        return _requeue_without_attempt(rows, now + NOT_SENT_DELAY, logged_error_code=code)
    if code is None:  # HTTP 400 sin código legible
        return _drop_rejected(rows, logged_error_code=None)
    if code in _RETRY_WITH_BACKOFF:
        return _retry_with_backoff(rows, code, now, max_attempts, jitter_fraction)
    if code == _SESSION_REVOKED:
        return _requeue_without_attempt(rows, now + NOT_SENT_DELAY, logged_error_code=code, mark_auth_error=True)
    if code == _AUTH_FAILED:
        until = now + AUTH_PAUSE
        return _requeue_without_attempt(rows, until, logged_error_code=code, pause_until=until)
    if code in _GATE_CODES:
        return _requeue_without_attempt(rows, now + NOT_SENT_DELAY, logged_error_code=code, gate_error_code=code)
    if code == _SIGNATURE_INVALID:
        return _plan_for_signature_error(rows, now, probe)
    return _drop_rejected(rows, logged_error_code=code)


def _plan_for_signature_error(rows: tuple[BatchRow, ...], now: datetime, probe: ProbeResult | None) -> BatchPlan:
    if probe is None:
        return BatchPlan(rows=(), needs_signature_probe=True, logged_error_code=_SIGNATURE_INVALID)
    if probe is ProbeResult.OK:
        return _drop_rejected(rows, logged_error_code=_SIGNATURE_INVALID)
    gate_code = _SIGNATURE_INVALID if probe is ProbeResult.SIGNATURE_INVALID else None
    return _requeue_without_attempt(
        rows, now + NOT_SENT_DELAY, logged_error_code=_SIGNATURE_INVALID, gate_error_code=gate_code
    )


def _requeue_without_attempt(
    rows: tuple[BatchRow, ...],
    next_attempt_at: datetime,
    *,
    logged_error_code: int | None,
    mark_auth_error: bool = False,
    pause_until: datetime | None = None,
    gate_error_code: int | None = None,
) -> BatchPlan:
    return BatchPlan(
        rows=tuple(RowPlan(row.row_id, OutboxState.PENDING, row.attempts, next_attempt_at) for row in rows),
        pause_pending_until=pause_until,
        mark_auth_error=mark_auth_error,
        gate_error_code=gate_error_code,
        logged_error_code=logged_error_code,
    )


def _drop_rejected(rows: tuple[BatchRow, ...], *, logged_error_code: int | None) -> BatchPlan:
    return BatchPlan(
        rows=tuple(
            RowPlan(row.row_id, OutboxState.DROPPED, row.attempts, drop_reason=DropReason.REJECTED) for row in rows
        ),
        logged_error_code=logged_error_code,
    )


def _retry_with_backoff(
    rows: tuple[BatchRow, ...], code: int, now: datetime, max_attempts: int, jitter_fraction: float
) -> BatchPlan:
    row_plans: list[RowPlan] = []
    for row in rows:
        attempts = row.attempts + 1
        if attempts >= max_attempts:
            row_plans.append(
                RowPlan(row.row_id, OutboxState.DROPPED, attempts, drop_reason=DropReason.RETRIES_EXHAUSTED)
            )
        else:
            next_attempt_at = now + backoff_delay(attempts, jitter_fraction)
            row_plans.append(RowPlan(row.row_id, OutboxState.PENDING, attempts, next_attempt_at))
    return BatchPlan(rows=tuple(row_plans), logged_error_code=code)
