"""Decisiones puras del bucle de señales de Last.fm.

Sin base de datos, red ni reloj propio: qué petición toca a cada señal, con qué clase de prioridad,
cuándo vence la siguiente lectura y qué hacer con cada tipo de error. El SQL está en
`signal_turn_store.py` y el bucle en `worker/signal_reader.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from melora.lastfm.pacer import Priority
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind

#: Todas las señales de `lastfm_signal_sync`.
SIGNALS = (
    "top_artists_1month",
    "top_artists_overall",
    "top_tracks_1month",
    "top_tracks_overall",
    "recent",
    "loved_incremental",
    "loved_full",
)
LOVED_INCREMENTAL = "loved_incremental"
LOVED_FULL = "loved_full"
RECENT = "recent"

PAGE_LIMIT = "200"
RECENT_WINDOW = timedelta(days=30)

#: `next_due_at` lleva jitter de hasta +10 %.
MAX_DUE_JITTER_FRACTION = 0.10

#: Refresco de cada señal.
REFRESH_EVERY: dict[str, timedelta] = {
    "top_artists_1month": timedelta(hours=24),
    "top_artists_overall": timedelta(days=7),
    "top_tracks_1month": timedelta(hours=24),
    "top_tracks_overall": timedelta(days=7),
    RECENT: timedelta(hours=6),
    LOVED_INCREMENTAL: timedelta(hours=6),
    LOVED_FULL: timedelta(days=7),
}

SIGNAL_PRIORITY: dict[str, Priority] = {
    **dict.fromkeys(SIGNALS, Priority.P4),
    LOVED_INCREMENTAL: Priority.P3,
    LOVED_FULL: Priority.P5,
}

#: Tras 4/9/13/17, un perfil inexistente o un vacío sospechoso: un día.
UNREADABLE_RETRY = timedelta(hours=24)
UNKNOWN_USER_RETRY = timedelta(hours=24)
FAILURE_BACKOFF_BASE = timedelta(seconds=60)
FAILURE_BACKOFF_MAX = timedelta(hours=6)
_MAX_DOUBLINGS = 30

_TOP_METHODS = {
    "top_artists_1month": ("user.getTopArtists", "1month"),
    "top_artists_overall": ("user.getTopArtists", "overall"),
    "top_tracks_1month": ("user.getTopTracks", "1month"),
    "top_tracks_overall": ("user.getTopTracks", "overall"),
}


@dataclass(frozen=True, slots=True)
class SignalRequest:
    method: str
    params: dict[str, str]


@dataclass(frozen=True, slots=True)
class DueSignal:
    signal: str
    next_due_at: datetime
    consecutive_failures: int
    page_cursor: int | None
    current_pass: int


@dataclass(frozen=True, slots=True)
class ErrorPlan:
    """Qué anotar y a quién avisar tras un error de lectura. Ninguno toca el vínculo."""

    outcome: str
    next_due_at: datetime
    counts_as_failure: bool
    #: Código para `gate.record_auth_failure` (29 abre el disyuntor y baja `r`; 10 y 26 paran).
    gate_error_code: int | None
    #: El error es de la instancia, no de la señal: seguir llamando no tiene sentido este turno.
    ends_turn: bool


def priority_for(signal: str) -> Priority:
    return SIGNAL_PRIORITY[signal]


def request_for(signal: str, username: str, now: datetime, page: int = 1) -> SignalRequest:
    """La petición de una señal. `user` y `from` no salen vacíos."""
    if signal in _TOP_METHODS:
        method, period = _TOP_METHODS[signal]
        return SignalRequest(method, {"user": username, "period": period, "limit": PAGE_LIMIT})
    if signal == RECENT:
        since = int((now - RECENT_WINDOW).timestamp())
        return SignalRequest(
            "user.getRecentTracks",
            {"user": username, "from": str(since), "limit": PAGE_LIMIT, "page": "1"},
        )
    if signal == LOVED_INCREMENTAL:
        return SignalRequest("user.getLovedTracks", {"user": username, "limit": PAGE_LIMIT, "page": "1"})
    if signal == LOVED_FULL:
        return SignalRequest("user.getLovedTracks", {"user": username, "limit": PAGE_LIMIT, "page": str(page)})
    raise ValueError(f"señal desconocida: {signal}")


def next_due_after_success(signal: str, now: datetime, jitter_fraction: float) -> datetime:
    return now + REFRESH_EVERY[signal] * (1 + _bounded(jitter_fraction))


def failure_backoff(failures_including_this: int, jitter_fraction: float) -> timedelta:
    """`min(6 h, 60 s · 2^(n-1))` con jitter; `n` ya cuenta el fallo actual."""
    doublings = min(max(failures_including_this - 1, 0), _MAX_DOUBLINGS)
    return min(FAILURE_BACKOFF_MAX, FAILURE_BACKOFF_BASE * 2**doublings) * (1 + _bounded(jitter_fraction))


def plan_read_error(
    error: LastFmReadError, *, now: datetime, consecutive_failures: int, jitter_fraction: float
) -> ErrorPlan:
    """Qué hacer con cada error de `user.*`.

    `consecutive_failures` es el valor guardado antes de este error.
    """
    kind = error.kind
    if kind is LastFmReadErrorKind.UNKNOWN_USER:
        return ErrorPlan("unknown_user", now + UNKNOWN_USER_RETRY, False, None, False)
    if kind is LastFmReadErrorKind.PRO_REQUIRED:
        # Error de la instancia, no de la señal ni del usuario: no suma fallo y corta el turno.
        return ErrorPlan("transient", now + failure_backoff(1, jitter_fraction), False, error.error_code or 33, True)
    if kind is LastFmReadErrorKind.RATE_LIMITED:
        # No suma fallo a este usuario: lo absorben el disyuntor y la tasa.
        return ErrorPlan("transient", now + failure_backoff(1, jitter_fraction), False, error.error_code or 29, True)
    if kind is LastFmReadErrorKind.INSTANCE_REJECTED:
        return ErrorPlan("transient", now + failure_backoff(1, jitter_fraction), False, error.error_code, True)
    if kind in (LastFmReadErrorKind.UNREADABLE, LastFmReadErrorKind.UNKNOWN_ENTITY):
        # Una lectura sin firma no prueba nada de la firma: sin parada.
        return ErrorPlan("unreadable", now + UNREADABLE_RETRY, True, None, False)
    outcome = "malformed" if kind is LastFmReadErrorKind.MALFORMED else "transient"
    backoff = failure_backoff(consecutive_failures + 1, jitter_fraction)
    return ErrorPlan(outcome, now + backoff, True, None, False)


def pick_next(due: Sequence[DueSignal]) -> DueSignal | None:
    """La más urgente por clase (P3 antes que P4 antes que P5) y, a igual clase, la más vencida."""
    return min(due, key=lambda item: (SIGNAL_PRIORITY[item.signal], item.next_due_at), default=None)


def _bounded(jitter_fraction: float) -> float:
    return min(max(jitter_fraction, 0.0), MAX_DUE_JITTER_FRACTION)
