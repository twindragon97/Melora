import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.loved_outcome import (
    LOVED_MAX_TRANSIENT_FAILURES,
    LovedOutcome,
    LovedOutcomeKind,
    next_after_transient,
    translate_queued,
)
from melora.lastfm.signal_turns import failure_backoff
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome

CASE = uuid.uuid4()
TRACK = uuid.uuid4()
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def test_resolved_auto_own_case_keeps_resolution_id():
    out = translate_queued(QueuedOutcome(ResolutionState.RESOLVED_AUTO, track_id=TRACK), CASE)
    assert out.kind == LovedOutcomeKind.RESOLVED
    assert out.track_id == TRACK
    assert out.own_case is True
    assert out.resolution_id == CASE


def test_awaiting_duration_defaults_to_false_in_translated_outcomes():
    assert translate_queued(QueuedOutcome(ResolutionState.RESOLVED_AUTO, track_id=TRACK), CASE).awaiting_duration is False
    assert LovedOutcome(LovedOutcomeKind.WAIT).awaiting_duration is False


def test_resolved_auto_reused_is_not_own_case():
    out = translate_queued(QueuedOutcome(ResolutionState.RESOLVED_AUTO, reused=True, track_id=TRACK), CASE)
    assert out.kind == LovedOutcomeKind.RESOLVED
    assert out.track_id == TRACK
    assert out.own_case is False
    assert out.resolution_id is None


def test_needs_choice_is_needs_pick_with_case():
    out = translate_queued(QueuedOutcome(ResolutionState.NEEDS_CHOICE), CASE)
    assert out.kind == LovedOutcomeKind.NEEDS_PICK
    assert out.resolution_id == CASE


def test_no_candidates_is_no_match():
    out = translate_queued(QueuedOutcome(ResolutionState.NO_CANDIDATES), CASE)
    assert out.kind == LovedOutcomeKind.NO_MATCH


def test_transient_failure_rate_limited():
    out = translate_queued(QueuedOutcome(ResolutionState.TRANSIENT_FAILURE, rate_limited=True), CASE)
    assert out.kind == LovedOutcomeKind.RATE_LIMITED


def test_transient_failure_plain_is_transient():
    out = translate_queued(QueuedOutcome(ResolutionState.TRANSIENT_FAILURE), CASE)
    assert out.kind == LovedOutcomeKind.TRANSIENT


def test_queued_with_daily_cap_waits_until_slot():
    until = NOW + timedelta(hours=3)
    out = translate_queued(QueuedOutcome(ResolutionState.QUEUED, daily_cap=True), CASE, daily_cap_until=until)
    assert out.kind == LovedOutcomeKind.WAIT
    assert out.until == until


def test_queued_without_cap_waits_without_date():
    until = NOW + timedelta(hours=3)
    out = translate_queued(QueuedOutcome(ResolutionState.QUEUED), CASE, daily_cap_until=until)
    assert out.kind == LovedOutcomeKind.WAIT
    assert out.until is None


def test_unexpected_state_is_rejected():
    with pytest.raises(ValueError):
        translate_queued(QueuedOutcome(state="nonsense"), CASE)  # type: ignore[arg-type]


def test_fifth_transient_failure_is_failed():
    assert LOVED_MAX_TRANSIENT_FAILURES == 5
    step = next_after_transient(4, now=NOW, jitter=0.0)
    assert step.failed is True
    assert step.not_before is None


@pytest.mark.parametrize("previous", [0, 1, 2, 3])
def test_earlier_transient_failures_stay_pending_with_backoff(previous):
    step = next_after_transient(previous, now=NOW, jitter=0.0)
    assert step.failed is False
    assert step.transient_failures == previous + 1
    assert step.not_before == NOW + failure_backoff(previous + 1, 0.0)
    assert step.not_before > NOW
