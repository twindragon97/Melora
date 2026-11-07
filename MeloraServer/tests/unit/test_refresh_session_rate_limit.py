"""`RefreshSessionRateLimiter`: 60/min por sesión en `/auth/refresh` (M4 §7.2).

Mismo estilo que `tests/unit/test_rate_limit.py`: se ejercita la clase
directamente, con el reloj controlado por `monkeypatch`, porque lo que hay
que demostrar es el conteo por clave, no una respuesta HTTP concreta (eso lo
cubre `tests/integration/test_refresh.py`).
"""

from __future__ import annotations

import pytest

from melora.interfaces.http import refresh_session_rate_limit as limiter_module
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter


def test_allows_requests_up_to_the_limit() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=3)

    results = [limiter.hit("session-a", now=0.0)[0] for _ in range(3)]

    assert results == [True, True, True]


def test_blocks_the_request_past_the_limit() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=3)

    for _ in range(3):
        limiter.hit("session-a", now=0.0)
    allowed, retry_after = limiter.hit("session-a", now=0.0)

    assert allowed is False
    assert retry_after > 0


def test_different_sessions_have_independent_counters() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)

    first_session_allowed = limiter.hit("session-a", now=0.0)[0]
    second_session_allowed = limiter.hit("session-b", now=0.0)[0]

    assert first_session_allowed is True
    assert second_session_allowed is True


def test_the_window_resets_after_sixty_seconds() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)

    limiter.hit("session-a", now=0.0)
    blocked = limiter.hit("session-a", now=1.0)[0]
    allowed_again = limiter.hit("session-a", now=61.0)[0]

    assert blocked is False
    assert allowed_again is True


def test_windows_dict_never_grows_past_the_hard_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter_module, "_MAX_TRACKED_SESSIONS", 50)
    limiter = RefreshSessionRateLimiter()

    for i in range(500):
        limiter.hit(f"session-{i}", now=1_000.0)

    assert len(limiter._windows) <= 50


def test_hard_cap_evicts_the_least_recently_used_entry_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(limiter_module, "_MAX_TRACKED_SESSIONS", 2)
    limiter = RefreshSessionRateLimiter()

    limiter.hit("session-1", now=1_000.0)
    limiter.hit("session-2", now=1_000.0)
    limiter.hit("session-1", now=1_000.0)  # reusar la marca como más reciente
    limiter.hit("session-3", now=1_000.0)

    assert set(limiter._windows.keys()) == {"session-1", "session-3"}


def test_purge_removes_a_window_expired_long_ago() -> None:
    limiter = RefreshSessionRateLimiter()

    limiter.hit("session-old", now=0.0)
    assert "session-old" in limiter._windows

    limiter.hit("session-new", now=10_000.0)

    assert "session-old" not in limiter._windows


def test_default_window_is_still_sixty_seconds() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)

    limiter.hit("a", now=0.0)
    assert limiter.hit("a", now=59.0)[0] is False
    assert limiter.hit("a", now=60.0)[0] is True


def test_configurable_window_resets_and_reports_retry_after_in_that_window() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=2, window_seconds=3600.0)

    limiter.hit("a", now=0.0)
    limiter.hit("a", now=1.0)
    allowed, retry_after = limiter.hit("a", now=100.0)

    assert allowed is False
    assert retry_after == 3500
    assert limiter.hit("a", now=3599.0)[0] is False
    assert limiter.hit("a", now=3600.0)[0] is True
