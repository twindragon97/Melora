"""M23a S6: la decisión de reemplazo (DM-7) y la conversión de filas, sin base de datos.

El SQL de `PostgresSignalStore` (atomicidad, `seen_pass`, guardia `FOR SHARE`) lo prueba la integración.
"""

from __future__ import annotations

from datetime import UTC, datetime

from melora.lastfm.signal_policy import (
    EMPTY_RETRY,
    REPLACEABLE_SIGNALS,
    decide_replacement,
    dedupe_rows,
    loved_rows,
    recent_rows,
    top_artist_rows,
)
from melora.providers.lastfm_signal_parsers import RecentTrackRow, TopArtistRow, TrackRow


def test_rows_replace_and_reset_the_empty_counter() -> None:
    decision = decide_replacement(row_count=3, has_previous_data=True, consecutive_empty=1)
    assert (decision.replace, decision.outcome, decision.consecutive_empty) == (True, "ok", 0)
    assert decision.retry_after is None


def test_first_empty_over_previous_data_keeps_them_and_retries_in_24h() -> None:
    decision = decide_replacement(row_count=0, has_previous_data=True, consecutive_empty=0)
    assert decision.replace is False
    assert decision.outcome == "empty"
    assert decision.consecutive_empty == 1
    assert decision.retry_after == EMPTY_RETRY


def test_second_empty_in_a_row_replaces() -> None:
    decision = decide_replacement(row_count=0, has_previous_data=True, consecutive_empty=1)
    assert (decision.replace, decision.consecutive_empty, decision.retry_after) == (True, 2, None)


def test_empty_without_previous_data_writes_nothing_and_refreshes_normally() -> None:
    decision = decide_replacement(row_count=0, has_previous_data=False, consecutive_empty=0)
    assert (decision.replace, decision.outcome, decision.retry_after) == (False, "empty", None)


def test_replaceable_signals_cover_the_five_non_loved_signals() -> None:
    assert set(REPLACEABLE_SIGNALS) == {
        "top_artists_1month", "top_artists_overall", "top_tracks_1month", "top_tracks_overall", "recent",
    }
    assert REPLACEABLE_SIGNALS["recent"] == (("recent_artist", ""), ("recent_track", ""))


def test_top_artists_keep_the_best_ranked_when_keys_collapse() -> None:
    rows = [
        TopArtistRow("Beyonce", "beyonce", 10, 1),
        TopArtistRow("Beyoncé", "beyonce", 9, 2),
    ]
    result = top_artist_rows(rows, "1month")
    assert [(r.artist_name, r.rank, r.period, r.title_key) for r in result] == [("Beyonce", 1, "1month", "")]


def test_loved_rows_have_no_period_and_keep_the_date() -> None:
    when = datetime(2026, 1, 1, tzinfo=UTC)
    [row] = loved_rows([TrackRow("A", "a", "T", "t", None, None, when)])
    assert (row.kind, row.period, row.event_at, row.playcount) == ("loved", "", when, None)


def test_recent_rows_aggregate_per_artist_and_per_track_with_the_last_date() -> None:
    old, new = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 5, tzinfo=UTC)
    rows = recent_rows([
        RecentTrackRow("A", "a", "One", "one", old),
        RecentTrackRow("A", "a", "Two", "two", new),
        RecentTrackRow("A", "a", "One", "one", new),
    ])
    by_identity = {(r.kind, r.title_key): r for r in rows}
    assert by_identity[("recent_artist", "")].playcount == 3
    assert by_identity[("recent_artist", "")].event_at == new
    assert by_identity[("recent_track", "one")].playcount == 2
    assert by_identity[("recent_track", "two")].playcount == 1
    assert len(rows) == 3


def test_dedupe_keeps_the_first_occurrence() -> None:
    [first] = loved_rows([TrackRow("A", "a", "T", "t", None, None, None)])
    assert dedupe_rows([first, first]) == [first]


def test_cf2_loved_sweep_may_delete_respeta_la_tolerancia() -> None:
    from melora.lastfm.signal_policy import loved_sweep_may_delete

    assert loved_sweep_may_delete(500, 500) is True
    assert loved_sweep_may_delete(497, 500) is True  # mínimo de 3 filas
    assert loved_sweep_may_delete(1000, 1100) is False  # 1 % de 1100 son 11
    assert loved_sweep_may_delete(1090, 1100) is True
    assert loved_sweep_may_delete(300, 500) is False
    assert loved_sweep_may_delete(3, 61) is False


def test_cf13_descartadas_fuera_de_la_tolerancia() -> None:
    from melora.lastfm.signal_policy import loved_drops_exceed_tolerance

    assert loved_drops_exceed_tolerance(49, 50) is True
    assert loved_drops_exceed_tolerance(4, 10) is True
    assert loved_drops_exceed_tolerance(3, 10) is False
    assert loved_drops_exceed_tolerance(1, 61) is False
    assert loved_drops_exceed_tolerance(7, 600) is True
    assert loved_drops_exceed_tolerance(6, 600) is False
