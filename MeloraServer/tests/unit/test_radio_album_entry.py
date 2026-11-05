"""Regla de elección de la pista de entrada de una radio pedida desde un álbum (M23c S11d, m23c §4.5)."""

from __future__ import annotations

import uuid

from melora.personalization.radio_on_demand import choose_album_entry_track

FIRST, SECOND, THIRD = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def test_the_most_listened_track_wins() -> None:
    assert choose_album_entry_track([(FIRST, 1), (SECOND, 4), (THIRD, 2)]) == SECOND


def test_without_listens_it_is_the_first_by_position() -> None:
    assert choose_album_entry_track([(FIRST, 0), (SECOND, 0), (THIRD, 0)]) == FIRST


def test_a_tie_keeps_the_earlier_position() -> None:
    assert choose_album_entry_track([(FIRST, 0), (SECOND, 3), (THIRD, 3)]) == SECOND


def test_an_empty_album_has_no_entry() -> None:
    assert choose_album_entry_track([]) is None
