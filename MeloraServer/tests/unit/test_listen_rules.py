"""M8 S2: regla D-167 y validaciones de §2.3.2, sin base de datos."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from melora.playback.models import (
    IncomingListen,
    ListenContextKind,
    ListenStatus,
    RejectionReason,
)
from melora.playback.rules import ListenWindow, counts_as_listen, validate_listen

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
WINDOW = ListenWindow()


def make(**overrides) -> IncomingListen:
    values = dict(
        client_listen_id=uuid.uuid4(),
        track_id=uuid.uuid4(),
        started_at=NOW - timedelta(hours=1),
        played_ms=95_000,
        duration_ms=190_000,
        context_kind="other",
        context_ref=None,
    )
    values.update(overrides)
    return IncomingListen(**values)


def test_duration_boundary_is_strictly_greater_than_30s() -> None:
    assert not counts_as_listen(30_000, 30_000)
    assert counts_as_listen(30_001, 15_000)


def test_half_boundary() -> None:
    assert not counts_as_listen(100_000, 49_999)
    assert counts_as_listen(100_000, 50_000)


def test_four_minutes_counts_on_a_long_track() -> None:
    assert not counts_as_listen(600_000, 239_999)
    assert counts_as_listen(600_000, 240_000)


def test_played_beyond_duration_tolerance_does_not_count() -> None:
    assert counts_as_listen(100_000, 105_000)
    assert not counts_as_listen(100_000, 105_001)


def test_valid_listen_has_no_status_and_carries_context() -> None:
    verdict = validate_listen(make(), NOW, WINDOW)
    assert verdict.status is None
    assert verdict.context is not None
    assert verdict.context.kind is ListenContextKind.OTHER


def test_not_counted_when_rule_fails() -> None:
    verdict = validate_listen(make(played_ms=10_000), NOW, WINDOW)
    assert verdict.status is ListenStatus.NOT_COUNTED


@pytest.mark.parametrize("duration", [0, -5, 3 * 60 * 60 * 1000 + 1])
def test_duration_out_of_range_is_not_counted(duration: int) -> None:
    verdict = validate_listen(make(duration_ms=duration, played_ms=duration), NOW, WINDOW)
    assert verdict.status is ListenStatus.NOT_COUNTED


def test_negative_played_is_not_counted() -> None:
    assert validate_listen(make(played_ms=-1), NOW, WINDOW).status is ListenStatus.NOT_COUNTED


def test_future_margin_inside_and_outside() -> None:
    # started_at + played_ms == now + 5 min exactamente: dentro.
    started = NOW + timedelta(minutes=5) - timedelta(milliseconds=95_000)
    assert validate_listen(make(started_at=started), NOW, WINDOW).status is None
    outside = started + timedelta(seconds=1)
    verdict = validate_listen(make(started_at=outside), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.FUTURE


def test_thirty_days_boundary() -> None:
    edge = NOW - timedelta(days=30)
    assert validate_listen(make(started_at=edge), NOW, WINDOW).status is None
    verdict = validate_listen(make(started_at=edge - timedelta(seconds=1)), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.TOO_OLD


@pytest.mark.parametrize(
    ("kind", "ref"),
    [
        ("podcast", None),
        ("genre", "jazz"),
        ("genre", None),
        ("album", "no-es-uuid"),
        ("artist", "tampoco"),
        ("playlist", "no-es-uuid"),
    ],
)
def test_incoherent_context_is_invalid(kind: str, ref: str | None) -> None:
    verdict = validate_listen(make(context_kind=kind, context_ref=ref), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.INVALID_CONTEXT


def test_context_ids_map_to_the_right_column() -> None:
    album_id, artist_id = uuid.uuid4(), uuid.uuid4()
    album = validate_listen(make(context_kind="album", context_ref=str(album_id)), NOW, WINDOW)
    artist = validate_listen(make(context_kind="artist", context_ref=str(artist_id)), NOW, WINDOW)
    genre = validate_listen(make(context_kind="genre", context_ref="rock"), NOW, WINDOW)
    assert (album.context.album_id, album.context.artist_id) == (album_id, None)
    assert (artist.context.artist_id, artist.context.album_id) == (artist_id, None)
    assert genre.context.genre == "rock"


def test_end_of_calendar_started_at_is_rejected_as_future_not_an_exception() -> None:
    end_of_time = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    verdict = validate_listen(make(started_at=end_of_time), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.FUTURE


def test_start_of_calendar_started_at_is_too_old() -> None:
    verdict = validate_listen(make(started_at=datetime.min.replace(tzinfo=timezone.utc)), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.TOO_OLD


def test_playlist_context_carries_only_the_playlist_id() -> None:
    playlist_id = uuid.uuid4()
    verdict = validate_listen(
        make(context_kind="playlist", context_ref=str(playlist_id)), NOW, WINDOW
    )
    assert verdict.status is None
    assert verdict.context.kind is ListenContextKind.PLAYLIST
    assert verdict.context.playlist_id == playlist_id
    assert (verdict.context.album_id, verdict.context.artist_id, verdict.context.genre) == (
        None,
        None,
        None,
    )


def test_liked_songs_context_has_no_id() -> None:
    verdict = validate_listen(make(context_kind="liked_songs", context_ref=None), NOW, WINDOW)
    assert verdict.status is None
    assert verdict.context.kind is ListenContextKind.LIKED_SONGS
    assert (
        verdict.context.album_id,
        verdict.context.artist_id,
        verdict.context.genre,
        verdict.context.playlist_id,
    ) == (None, None, None, None)


@pytest.mark.parametrize("ref", [str(uuid.uuid4()), "rock", ""])
def test_liked_songs_context_with_an_id_is_invalid(ref: str) -> None:
    verdict = validate_listen(make(context_kind="liked_songs", context_ref=ref), NOW, WINDOW)
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.INVALID_CONTEXT


_BROWSE_ID = "MPREb_abc123-_XY"


def test_external_album_valido_lleva_browse_id_y_titulo_sin_espacios() -> None:
    verdict = validate_listen(
        make(context_kind="external_album", context_ref=_BROWSE_ID, context_title="  Un album  "),
        NOW,
        WINDOW,
    )
    assert verdict.status is None
    assert verdict.context.kind is ListenContextKind.EXTERNAL_ALBUM
    assert verdict.context.external_album_browse_id == _BROWSE_ID
    assert verdict.context.external_album_title == "Un album"
    assert (
        verdict.context.album_id,
        verdict.context.artist_id,
        verdict.context.genre,
        verdict.context.playlist_id,
    ) == (None, None, None, None)


@pytest.mark.parametrize(
    ("ref", "title"),
    [
        (None, "t"),
        ("", "t"),
        (str(uuid.uuid4()), "t"),
        ("OLAK5uy_abc", "t"),
        ("MPREb_", "t"),
        ("MPREb_" + "a" * 33, "t"),
        (_BROWSE_ID, None),
        (_BROWSE_ID, ""),
        (_BROWSE_ID, "   "),
        (_BROWSE_ID, "t" * 501),
        (_BROWSE_ID, "Disco\x00Uno"),
        (_BROWSE_ID, "Disco‮Uno"),
        (_BROWSE_ID, "Disco​Uno"),
        (_BROWSE_ID, "Disco\x85Uno"),
    ],
)
def test_external_album_con_id_o_titulo_invalido_es_invalid_context(
    ref: str | None, title: str | None
) -> None:
    verdict = validate_listen(
        make(context_kind="external_album", context_ref=ref, context_title=title), NOW, WINDOW
    )
    assert verdict.status is ListenStatus.REJECTED
    assert verdict.reason is RejectionReason.INVALID_CONTEXT


def test_external_album_titulo_de_500_tras_recortar_es_valido() -> None:
    verdict = validate_listen(
        make(
            context_kind="external_album",
            context_ref=_BROWSE_ID,
            context_title=" " + "t" * 500 + " ",
        ),
        NOW,
        WINDOW,
    )
    assert verdict.status is None
