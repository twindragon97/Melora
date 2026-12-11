"""S7: decisiones puras del bucle de señales (qué se pide, cuándo vence, qué hacer con cada error)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.pacer import Priority
from melora.lastfm.signal_turns import (
    SIGNALS,
    DueSignal,
    failure_backoff,
    next_due_after_success,
    pick_next,
    plan_read_error,
    priority_for,
    request_for,
)
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)
METHOD = "user.getTopArtists"


def _error(kind: LastFmReadErrorKind, code: int | None = None) -> LastFmReadError:
    return LastFmReadError(kind, METHOD, code)


@pytest.mark.parametrize(
    ("kind", "code", "outcome", "wait", "counts", "gate_code", "ends_turn"),
    [
        (LastFmReadErrorKind.UNKNOWN_USER, 6, "unknown_user", timedelta(hours=24), False, None, False),
        (LastFmReadErrorKind.RATE_LIMITED, 29, "transient", timedelta(seconds=60), False, 29, True),
        (LastFmReadErrorKind.INSTANCE_REJECTED, 26, "transient", timedelta(seconds=60), False, 26, True),
        (LastFmReadErrorKind.INSTANCE_REJECTED, 10, "transient", timedelta(seconds=60), False, 10, True),
        (LastFmReadErrorKind.PRO_REQUIRED, 33, "transient", timedelta(seconds=60), False, 33, True),
        (LastFmReadErrorKind.UNREADABLE, 17, "unreadable", timedelta(hours=24), True, None, False),
        (LastFmReadErrorKind.UNKNOWN_ENTITY, 6, "unreadable", timedelta(hours=24), True, None, False),
        (LastFmReadErrorKind.TRANSIENT, None, "transient", timedelta(seconds=60), True, None, False),
        (LastFmReadErrorKind.MALFORMED, None, "malformed", timedelta(seconds=60), True, None, False),
    ],
)
def test_tabla_de_errores_del_apartado_6(
    kind: LastFmReadErrorKind,
    code: int | None,
    outcome: str,
    wait: timedelta,
    counts: bool,
    gate_code: int | None,
    ends_turn: bool,
) -> None:
    plan = plan_read_error(_error(kind, code), now=NOW, consecutive_failures=0, jitter_fraction=0.0)
    assert (plan.outcome, plan.next_due_at - NOW, plan.counts_as_failure) == (outcome, wait, counts)
    assert (plan.gate_error_code, plan.ends_turn) == (gate_code, ends_turn)


def test_un_29_nunca_suma_fallo_aunque_el_usuario_ya_fallara() -> None:
    plan = plan_read_error(
        _error(LastFmReadErrorKind.RATE_LIMITED, 29), now=NOW, consecutive_failures=7, jitter_fraction=0.0
    )
    assert plan.counts_as_failure is False
    assert plan.next_due_at - NOW == timedelta(seconds=60)


def test_un_429_sin_codigo_se_envia_a_la_puerta_como_29() -> None:
    plan = plan_read_error(
        _error(LastFmReadErrorKind.RATE_LIMITED, None), now=NOW, consecutive_failures=0, jitter_fraction=0.0
    )
    assert plan.gate_error_code == 29


@pytest.mark.parametrize(
    ("failures_before", "expected"),
    [(0, 60), (1, 120), (2, 240), (3, 480), (8, 15360), (9, 6 * 3600), (500, 6 * 3600)],
)
def test_espera_de_fallos_duplica_y_topa_a_las_6_horas(failures_before: int, expected: int) -> None:
    plan = plan_read_error(
        _error(LastFmReadErrorKind.TRANSIENT), now=NOW, consecutive_failures=failures_before, jitter_fraction=0.0
    )
    assert plan.next_due_at - NOW == timedelta(seconds=expected)


def test_el_jitter_se_acota_a_un_10_por_ciento() -> None:
    assert failure_backoff(1, 0.1) == timedelta(seconds=66)
    assert failure_backoff(1, 5.0) == timedelta(seconds=66)
    assert failure_backoff(1, -1.0) == timedelta(seconds=60)


@pytest.mark.parametrize(
    ("signal", "hours"),
    [
        ("top_artists_1month", 24),
        ("top_artists_overall", 7 * 24),
        ("top_tracks_1month", 24),
        ("top_tracks_overall", 7 * 24),
        ("recent", 6),
        ("loved_incremental", 6),
        ("loved_full", 7 * 24),
    ],
)
def test_refresco_de_cada_senal(signal: str, hours: int) -> None:
    assert next_due_after_success(signal, NOW, 0.0) == NOW + timedelta(hours=hours)
    assert next_due_after_success(signal, NOW, 0.1) == NOW + timedelta(hours=hours) * 1.1
    assert next_due_after_success(signal, NOW, 9.0) == NOW + timedelta(hours=hours) * 1.1


def test_clases_de_prioridad() -> None:
    assert priority_for("loved_incremental") is Priority.P3
    assert priority_for("loved_full") is Priority.P5
    assert {priority_for(s) for s in SIGNALS if s not in ("loved_incremental", "loved_full")} == {Priority.P4}


def test_peticiones_de_los_top() -> None:
    artists = request_for("top_artists_overall", "yo", NOW)
    assert (artists.method, artists.params) == (
        "user.getTopArtists",
        {"user": "yo", "period": "overall", "limit": "200"},
    )
    tracks = request_for("top_tracks_1month", "yo", NOW)
    assert (tracks.method, tracks.params["period"]) == ("user.getTopTracks", "1month")


def test_recent_pide_la_pagina_1_desde_hace_30_dias() -> None:
    request = request_for("recent", "yo", NOW)
    assert request.method == "user.getRecentTracks"
    assert request.params == {
        "user": "yo",
        "from": str(int((NOW - timedelta(days=30)).timestamp())),
        "limit": "200",
        "page": "1",
    }


def test_loved_incremental_siempre_pagina_1_y_loved_full_la_del_cursor() -> None:
    assert request_for("loved_incremental", "yo", NOW, page=4).params["page"] == "1"
    full = request_for("loved_full", "yo", NOW, page=4)
    assert (full.method, full.params["page"]) == ("user.getLovedTracks", "4")


@pytest.mark.parametrize("signal", SIGNALS)
def test_ninguna_peticion_lleva_parametros_vacios(signal: str) -> None:
    assert all(request_for(signal, "yo", NOW).params.values())


def test_senal_desconocida_no_sale() -> None:
    with pytest.raises(ValueError):
        request_for("top_tags", "yo", NOW)


def _due(signal: str, minutes_ago: int) -> DueSignal:
    return DueSignal(signal, NOW - timedelta(minutes=minutes_ago), 0, None, 0)


def test_pick_next_va_por_clase_y_luego_por_la_mas_vencida() -> None:
    due = [_due("loved_full", 500), _due("recent", 10), _due("top_artists_1month", 90), _due("loved_incremental", 1)]
    assert pick_next(due).signal == "loved_incremental"  # type: ignore[union-attr]
    assert pick_next(due[:3]).signal == "top_artists_1month"  # type: ignore[union-attr]
    assert pick_next(due[:1]).signal == "loved_full"  # type: ignore[union-attr]
    assert pick_next([]) is None
