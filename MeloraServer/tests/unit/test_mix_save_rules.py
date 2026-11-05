"""Lógica pura de guardar un mix como playlist (M23c S8)."""

import uuid
from datetime import date

import pytest

from melora.library.rules import NAME_MAX_LENGTH
from melora.personalization.mix_save import (
    MixSaveStatus,
    classify_existing_save,
    is_generation_gone,
    mix_title_or_default,
    saved_playlist_name,
)

MIX = uuid.uuid4()


def test_name_uses_english_abbreviated_month_and_day_without_zero():
    assert saved_playlist_name("Discovery Mix", date(2026, 11, 5)) == "Discovery Mix · Nov 5"
    assert saved_playlist_name("Deep Cuts", date(2026, 1, 21)) == "Deep Cuts · Jan 21"


def test_long_title_is_trimmed_keeping_the_date():
    name = saved_playlist_name("A" * 300, date(2026, 12, 31))
    assert len(name) == NAME_MAX_LENGTH
    assert name.endswith(" · Dec 31")


def test_missing_title_falls_back_to_the_kind_title():
    assert mix_title_or_default(None, "daily", 2) == "Daily Mix 2"
    assert mix_title_or_default(None, "artist", 0) == "Artist"
    assert mix_title_or_default("Rock mix", "genre", 0) == "Rock mix"


@pytest.mark.parametrize(
    ("generation", "current", "items", "gone"),
    [(8, 7, 0, True), (7, 7, 0, False), (6, 7, 50, False), (4, 7, 0, True)],
)
def test_generation_gone(generation, current, items, gone):
    assert is_generation_gone(generation, current, items) is gone


def _classify(*, other_mix=False, generation=3, deleted=False):
    return classify_existing_save(
        existing_mix_id=uuid.uuid4() if other_mix else MIX,
        existing_generation=generation,
        existing_is_deleted=deleted,
        mix_id=MIX,
        generation=3,
    )


def test_same_content_is_a_replay():
    assert _classify() is MixSaveStatus.REPLAYED


def test_other_mix_or_generation_is_key_reuse():
    assert _classify(other_mix=True) is MixSaveStatus.KEY_REUSED
    assert _classify(generation=4) is MixSaveStatus.KEY_REUSED


def test_deleted_replay_is_not_found_but_conflict_wins():
    assert _classify(deleted=True) is MixSaveStatus.NOT_FOUND
    assert _classify(deleted=True, generation=4) is MixSaveStatus.KEY_REUSED
