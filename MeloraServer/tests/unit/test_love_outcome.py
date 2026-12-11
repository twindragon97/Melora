from __future__ import annotations

from datetime import UTC, datetime

import pytest

from melora.lastfm.love_outcome import LoveFate, plan_love_outcome
from melora.lastfm.scrobble_outcome import NOT_SENT_DELAY
from melora.providers.lastfm_client import Delivery, LastFmError, LastFmErrorKind

NOW = datetime(2026, 12, 11, 12, 0, 0, tzinfo=UTC)


def _plan(error: LastFmError):
    return plan_love_outcome(error, attempts=2, now=NOW, max_attempts=8, jitter_fraction=0.0)


@pytest.mark.parametrize(
    "error",
    [
        LastFmError(LastFmErrorKind.PRO_REQUIRED, 33, Delivery.NOT_SENT),
        # Un 33 que llegue con otra entrega o tipo tampoco se rechaza.
        LastFmError(LastFmErrorKind.PERMANENT, 33, Delivery.REJECTED),
    ],
)
def test_el_33_reencola_sin_rechazar_ni_gastar_intentos(error: LastFmError) -> None:
    plan = _plan(error)
    assert plan.fate is LoveFate.REQUEUE
    assert plan.attempts == 2
    assert plan.next_attempt_at == NOW + NOT_SENT_DELAY
    assert plan.logged_error_code == 33
    assert plan.gate_error_code == 33


def test_otro_codigo_permanente_sigue_rechazandose() -> None:
    plan = _plan(LastFmError(LastFmErrorKind.PERMANENT, 6, Delivery.REJECTED))
    assert plan.fate is LoveFate.REJECTED
