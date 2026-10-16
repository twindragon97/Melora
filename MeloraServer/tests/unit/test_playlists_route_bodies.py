"""Forma de las respuestas de lectura de playlists (M9 S3, `m9-playlists.md` §2.2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.routes.playlists import (
    _not_found_response,
    playlist_detail_body,
    playlist_list_body,
    playlist_summary_body,
)
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import PlaylistDetail, PlaylistItemRecord, PlaylistSummary

_SUMMARY = PlaylistSummary(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    name="Gym",
    description=None,
    track_count=0,
    created_at=datetime(2026, 10, 1, 8, 0, tzinfo=UTC),
    updated_at=datetime(2026, 10, 2, 9, 30, 15, 123000, tzinfo=UTC),
    revision=7,
)


def test_summary_has_the_documented_fields() -> None:
    assert playlist_summary_body(_SUMMARY) == {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "Gym",
        "description": None,
        "track_count": 0,
        "created_at": "2026-10-01T08:00:00.000000Z",
        "updated_at": "2026-10-02T09:30:15.123000Z",
        "revision": 7,
        "artwork": None,
    }


def test_list_keeps_the_order_it_receives() -> None:
    other = PlaylistSummary(**{**_SUMMARY.__dict__, "name": "Otra"})
    body = playlist_list_body([other, _SUMMARY])
    assert [item["name"] for item in body["items"]] == ["Otra", "Gym"]


def test_empty_detail_has_envelope_and_zero_duration() -> None:
    body = playlist_detail_body(PlaylistDetail(_SUMMARY, []), {}, {}, frozenset())
    assert body["items"] == []
    assert body["playlist"]["total_duration_ms"] == 0
    assert body["track_list"] == {
        "kind": "playlist",
        "id": "00000000-0000-4000-8000-000000000001",
        "supports_bulk_download": False,
        "revision": 7,
    }


def test_not_found_body_is_the_same_whatever_the_reason() -> None:
    first = json.loads(_not_found_response("req-1").body)
    second = json.loads(_not_found_response("req-1").body)
    assert first == second
    assert first["code"] == "playlist.not_found"


def test_first_row_has_position_one_while_store_index_is_zero() -> None:
    track_id = UUID("00000000-0000-4000-8000-0000000000aa")
    item_id = UUID("00000000-0000-4000-8000-0000000000bb")
    track = LocalTrackMetadata(
        track_id=track_id,
        title="Pista",
        duration_ms=200_000,
        variant={},
        variant_key="v",
        album_id=None,
        album_title=None,
        artists=(),
        shared_availability=TrackAvailability.METADATA_ONLY,
    )
    projection = TrackProjection(availability=RowAvailability.NOT_AVAILABLE, audio=None)
    record = PlaylistItemRecord(
        item_id=item_id, track_id=track_id, position=0, added_at=_SUMMARY.created_at
    )
    body = playlist_detail_body(
        PlaylistDetail(_SUMMARY, [record]), {track_id: track}, {track_id: projection}, frozenset()
    )
    row = body["items"][0]["row"]
    assert row["position"] == 1
    assert row["item_id"] == str(item_id)
    assert body["playlist"]["total_duration_ms"] == 200_000
