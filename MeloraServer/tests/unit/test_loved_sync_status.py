"""Derivación pura del bloque `loved_sync`."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.loved_sync_status import (
    FAILING_PAUSE_AFTER,
    SYNC_NOW_INTERVAL,
    SYNCING_WINDOW,
    LovedSyncInputs,
    derive_loved_sync_status,
    loved_sync_not_started,
)

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
LAST_SUCCESS = NOW - timedelta(hours=1)

QUIET = LovedSyncInputs(
    total=61, added=50, pending=0, needs_pick=3, not_found=2, failed=2,
    initial_completed_at=NOW - timedelta(days=1), sync_now_at=None,
    incremental_last_outcome="ok", incremental_last_success_at=LAST_SUCCESS,
    incremental_failing_since=None, full_last_outcome="ok",
    link_status="linked", now=NOW,
)


def derive(**changes):
    return derive_loved_sync_status(replace(QUIET, **changes))


def test_up_to_date_copies_counts_and_last_synced_at():
    status = derive()
    assert (status.state, status.paused_reason) == ("up_to_date", None)
    assert (status.total, status.added, status.pending) == (61, 50, 0)
    assert (status.needs_pick, status.not_found, status.failed) == (3, 2, 2)
    assert status.last_synced_at == LAST_SUCCESS
    assert status.sync_now_available_at is None


def test_pro_required_pauses_with_its_own_reason():
    status = derive(pro_required=True)
    assert (status.state, status.paused_reason) == ("paused", "lastfm_pro_required")


def test_pro_required_pauses_even_before_the_initial_import_completes():
    assert derive(pro_required=True, initial_completed_at=None).paused_reason == "lastfm_pro_required"


def test_a_broken_user_session_outranks_pro_required():
    assert derive(pro_required=True, link_status="auth_error").paused_reason == "lastfm_unreachable"


def test_pro_required_outranks_the_read_failures_it_caused():
    status = derive(
        pro_required=True,
        incremental_last_outcome="unreadable",
        incremental_failing_since=NOW - FAILING_PAUSE_AFTER - timedelta(seconds=1),
    )
    assert status.paused_reason == "lastfm_pro_required"


def test_without_pro_required_nothing_is_paused():
    assert derive(pro_required=False).paused_reason is None


def test_importing_until_initial_completed():
    assert derive(initial_completed_at=None).state == "importing"


def test_syncing_with_pending_items():
    assert derive(pending=4).state == "syncing"


def test_pending_never_up_to_date_even_after_sync_now_window():
    status = derive(pending=1, sync_now_at=NOW - timedelta(hours=3))
    assert status.state == "syncing"


def test_syncing_after_recent_sync_now_without_newer_read():
    assert derive(sync_now_at=NOW - timedelta(minutes=2)).state == "syncing"


def test_syncing_when_sync_now_and_never_read():
    status = derive(sync_now_at=NOW - timedelta(minutes=1), incremental_last_success_at=None)
    assert status.state == "syncing"
    assert status.last_synced_at is None


def test_sync_now_answered_by_a_later_read_is_up_to_date():
    status = derive(sync_now_at=NOW - timedelta(minutes=3), incremental_last_success_at=NOW - timedelta(minutes=1))
    assert status.state == "up_to_date"


def test_syncing_expires_after_ten_minutes():
    just_inside = derive(sync_now_at=NOW - SYNCING_WINDOW + timedelta(seconds=1))
    at_limit = derive(sync_now_at=NOW - SYNCING_WINDOW)
    assert just_inside.state == "syncing"
    assert at_limit.state == "up_to_date"


@pytest.mark.parametrize("outcome", ["unreadable", "unknown_user"])
def test_paused_unreachable_by_outcome(outcome):
    status = derive(incremental_last_outcome=outcome)
    assert (status.state, status.paused_reason) == ("paused", "lastfm_unreachable")


def test_paused_unreachable_when_failing_over_24h():
    status = derive(incremental_failing_since=NOW - FAILING_PAUSE_AFTER - timedelta(seconds=1))
    assert (status.state, status.paused_reason) == ("paused", "lastfm_unreachable")


def test_failing_under_24h_does_not_pause():
    assert derive(incremental_failing_since=NOW - FAILING_PAUSE_AFTER + timedelta(seconds=1)).state == "up_to_date"


def test_paused_when_loved_full_is_malformed_d320():
    status = derive(full_last_outcome="malformed")
    assert (status.state, status.paused_reason) == ("paused", "lastfm_incomplete")


def test_malformed_before_initial_import_is_importing_not_paused():
    assert derive(full_last_outcome="malformed", initial_completed_at=None).state == "importing"


def test_unreachable_wins_over_other_reasons():
    status = derive(incremental_last_outcome="unreadable", full_last_outcome="malformed")
    assert status.paused_reason == "lastfm_unreachable"


def test_paused_wins_over_importing_and_syncing():
    assert derive(incremental_last_outcome="unreadable", initial_completed_at=None).state == "paused"
    assert derive(full_last_outcome="malformed", pending=5, sync_now_at=NOW).state == "paused"


def test_importing_wins_over_syncing():
    assert derive(initial_completed_at=None, pending=5).state == "importing"


def test_sync_now_available_at_inside_and_outside_window():
    accepted = NOW - timedelta(minutes=2)
    assert derive(sync_now_at=accepted).sync_now_available_at == accepted + SYNC_NOW_INTERVAL
    assert derive(sync_now_at=NOW - SYNC_NOW_INTERVAL).sync_now_available_at is None
    assert derive(sync_now_at=None).sync_now_available_at is None


def test_paused_still_reports_sync_now_availability():
    accepted = NOW - timedelta(minutes=1)
    status = derive(incremental_last_outcome="unreadable", sync_now_at=accepted)
    assert status.sync_now_available_at == accepted + SYNC_NOW_INTERVAL


def test_auth_error_link_pauses_unreachable_r85():
    status = derive(link_status="auth_error")
    assert (status.state, status.paused_reason) == ("paused", "lastfm_unreachable")


def test_auth_error_link_wins_over_importing_and_syncing_r85():
    assert derive(link_status="auth_error", initial_completed_at=None).state == "paused"
    assert derive(link_status="auth_error", pending=5).paused_reason == "lastfm_unreachable"


def test_auth_error_without_sync_row_is_paused_r85():
    status = loved_sync_not_started("auth_error")
    assert (status.state, status.paused_reason) == ("paused", "lastfm_unreachable")
    assert (status.total, status.last_synced_at) == (0, None)


def test_linked_without_sync_row_is_importing():
    status = loved_sync_not_started("linked")
    assert (status.state, status.paused_reason) == ("importing", None)


def test_initial_done_without_incremental_row_is_syncing_not_up_to_date_r86():
    status = derive(
        incremental_last_outcome=None, incremental_last_success_at=None, incremental_failing_since=None
    )
    assert status.state == "syncing"
