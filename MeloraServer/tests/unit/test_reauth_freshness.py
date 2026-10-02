"""`reauth_is_fresh` (ADR-0006 §8): `now() - reauth_at <= 5 min`, y nada más.

Es la única función que decide la frescura; las pruebas de integración la
ejercitan a través de la ruta, estas fijan sus bordes sin base de datos.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from melora.identity.reauth import REAUTH_MAX_AGE, reauth_is_fresh

_NOW = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)


def test_the_window_is_five_minutes() -> None:
    assert REAUTH_MAX_AGE == timedelta(minutes=5)


def test_never_reauthenticated_is_not_fresh() -> None:
    assert reauth_is_fresh(None, _NOW) is False


def test_a_reauth_just_now_is_fresh() -> None:
    assert reauth_is_fresh(_NOW, _NOW) is True


def test_exactly_five_minutes_old_is_still_fresh() -> None:
    assert reauth_is_fresh(_NOW - REAUTH_MAX_AGE, _NOW) is True


def test_one_microsecond_past_five_minutes_is_expired() -> None:
    assert reauth_is_fresh(_NOW - REAUTH_MAX_AGE - timedelta(microseconds=1), _NOW) is False


def test_a_reauth_in_the_future_is_not_fresh() -> None:
    """Un reloj desajustado o una fila manipulada: una guarda de seguridad cierra."""
    assert reauth_is_fresh(_NOW + timedelta(seconds=1), _NOW) is False
