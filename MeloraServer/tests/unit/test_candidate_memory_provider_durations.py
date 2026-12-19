"""Duración de una clave según el proveedor que aportó el candidato y los que se pueden leer."""

from __future__ import annotations

from melora.personalization.candidate_memory import (
    NoDuration,
    Seconds,
    Unqueried,
    combine_provider_durations,
    preferred_providers,
    settle_unfetchable,
)
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.tag_fill import TagTrack

BOTH = ("lastfm", "listenbrainz")


def test_preferred_provider_with_seconds_wins_over_the_first_readable() -> None:
    states = {"lastfm": Seconds(200), "listenbrainz": Seconds(210)}
    assert combine_provider_durations(states, readable=BOTH, preferred="listenbrainz") == Seconds(210)


def test_without_preference_the_first_readable_with_seconds_wins() -> None:
    states = {"lastfm": Seconds(200), "listenbrainz": Seconds(210)}
    assert combine_provider_durations(states, readable=BOTH) == Seconds(200)


def test_preferred_without_duration_falls_back_to_another_provider_with_seconds() -> None:
    states = {"lastfm": NoDuration(), "listenbrainz": Seconds(210)}
    assert combine_provider_durations(states, readable=BOTH, preferred="lastfm") == Seconds(210)


def test_preferred_unqueried_falls_back_to_another_provider_with_seconds() -> None:
    states = {"listenbrainz": Seconds(210)}
    assert combine_provider_durations(states, readable=BOTH, preferred="lastfm") == Seconds(210)


def test_only_no_duration_is_no_duration() -> None:
    states = {"lastfm": NoDuration(), "listenbrainz": Unqueried()}
    assert combine_provider_durations(states, readable=BOTH, preferred="lastfm") == NoDuration()


def test_expired_rows_are_unqueried() -> None:
    states = {"lastfm": Unqueried(), "listenbrainz": Unqueried()}
    assert combine_provider_durations(states, readable=BOTH) == Unqueried()


def test_no_rows_is_unqueried() -> None:
    assert combine_provider_durations({}, readable=BOTH, preferred="lastfm") == Unqueried()


def test_a_provider_that_is_not_readable_is_ignored_even_when_preferred() -> None:
    states = {"lastfm": Seconds(200), "listenbrainz": Seconds(210)}
    assert combine_provider_durations(states, readable=("listenbrainz",), preferred="lastfm") == Seconds(210)


def test_a_non_readable_provider_alone_gives_nothing() -> None:
    states = {"lastfm": Seconds(200)}
    assert combine_provider_durations(states, readable=("listenbrainz",), preferred="lastfm") == Unqueried()
    assert combine_provider_durations(states, readable=(), preferred="lastfm") == Unqueried()


def test_a_non_readable_no_duration_does_not_count() -> None:
    states = {"lastfm": NoDuration()}
    assert combine_provider_durations(states, readable=("listenbrainz",)) == Unqueried()


def test_unqueried_becomes_no_duration_when_nothing_can_be_fetched() -> None:
    durations = {("a", "1"): Unqueried(), ("a", "2"): Seconds(200), ("a", "3"): NoDuration()}
    assert settle_unfetchable(durations, fetchable=()) == {
        ("a", "1"): NoDuration(),
        ("a", "2"): Seconds(200),
        ("a", "3"): NoDuration(),
    }


def test_durations_are_unchanged_when_some_provider_can_be_asked() -> None:
    durations = {("a", "1"): Unqueried(), ("a", "2"): Seconds(200)}
    assert settle_unfetchable(durations, fetchable=("lastfm",)) == durations


def test_listenbrainz_alone_does_not_keep_an_unqueried_duration_waiting() -> None:
    durations = {("a", "1"): Unqueried(), ("a", "2"): Seconds(200)}
    assert settle_unfetchable(durations, fetchable=("listenbrainz",)) == {
        ("a", "1"): NoDuration(),
        ("a", "2"): Seconds(200),
    }


def test_preferred_providers_come_from_top_tracks_and_tag_tracks() -> None:
    top = {"a": (TopTrack("T1", "t1", 1, provider="listenbrainz"), TopTrack("T2", "t2", 2, provider="lastfm"))}
    tags = {"rock": (TagTrack("b", "t3", 1, provider="listenbrainz"),)}
    assert preferred_providers(top, tags) == {
        ("a", "t1"): "listenbrainz",
        ("a", "t2"): "lastfm",
        ("b", "t3"): "listenbrainz",
    }


def test_preferred_providers_keep_the_first_one_seen_for_a_repeated_key() -> None:
    top = {"a": (TopTrack("T1", "t1", 1, provider="listenbrainz"),)}
    tags = {"rock": (TagTrack("a", "t1", 1, provider="lastfm"),)}
    assert preferred_providers(top, tags) == {("a", "t1"): "listenbrainz"}
