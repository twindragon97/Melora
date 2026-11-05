"""Forma de las respuestas de lectura de playlists (M9 S3, `m9-playlists.md` §2.2)."""

from __future__ import annotations

import json

import pytest
from datetime import UTC, datetime
from uuid import UUID

from melora.interfaces.http.list_bulk import NO_BULK
from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.routes.playlists import (
    _not_found_response,
    clean_changes,
    parse_if_match,
    revision_response,
    write_failure_response,
    playlist_detail_body,
    playlist_list_body,
    playlist_summary_body,
)
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import (
    PlaylistChanges,
    PlaylistDetail,
    PlaylistItemRecord,
    PlaylistSummary,
    TrackUserState,
    WriteOutcome,
    WriteStatus,
)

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
    assert playlist_summary_body(_SUMMARY, []) == {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "Gym",
        "description": None,
        "track_count": 0,
        "unresolved_count": 0,
        "origin": None,
        "saved_from_mix": None,
        "created_at": "2026-10-01T08:00:00.000000Z",
        "updated_at": "2026-10-02T09:30:15.123000Z",
        "revision": 7,
        "artwork": None,
        "artwork_tiles": [],
    }


def test_list_keeps_the_order_it_receives() -> None:
    other = PlaylistSummary(**{**_SUMMARY.__dict__, "name": "Otra"})
    body = playlist_list_body([other, _SUMMARY])
    assert [item["name"] for item in body["items"]] == ["Otra", "Gym"]


def test_empty_detail_has_envelope_and_zero_duration() -> None:
    body = playlist_detail_body(PlaylistDetail(_SUMMARY, []), {}, {}, frozenset(), {}, NO_BULK)
    assert body["items"] == []
    assert body["playlist"]["total_duration_ms"] == 0
    assert body["track_list"] == {
        "kind": "playlist",
        "id": "00000000-0000-4000-8000-000000000001",
        "supports_bulk_download": True,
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
    liked_at = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
    state = TrackUserState(is_liked=True, added_at=liked_at, in_library=True)
    body = playlist_detail_body(
        PlaylistDetail(_SUMMARY, [record]),
        {track_id: track},
        {track_id: projection},
        frozenset(),
        {track_id: state},
        NO_BULK,
    )
    row = body["items"][0]["row"]
    assert row["position"] == 1
    assert row["item_id"] == str(item_id)
    assert body["playlist"]["total_duration_ms"] == 200_000
    # El `user_state` de la fila es el que llega del cargador, no un literal.
    assert row["user_state"] == {
        "is_liked": True,
        "in_library": True,
        "added_at": "2026-10-03T10:00:00.000000Z",
    }


def test_pista_sin_estado_cargado_falla_en_vez_de_emitir_false() -> None:
    track_id = UUID("00000000-0000-4000-8000-0000000000aa")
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
        item_id=UUID("00000000-0000-4000-8000-0000000000bb"),
        track_id=track_id,
        position=0,
        added_at=_SUMMARY.created_at,
    )
    with pytest.raises(KeyError):
        playlist_detail_body(
            PlaylistDetail(_SUMMARY, [record]),
            {track_id: track},
            {track_id: projection},
            frozenset(),
            {},
            NO_BULK,
        )


@pytest.mark.parametrize(
    ("header", "expected"),
    [('"7"', 7), (' "0" ', 0), (None, None), ("*", None), ('W/"7"', None), ("7", None), ('""', None)],
)
def test_parse_if_match_accepts_only_a_strong_quoted_revision(header, expected) -> None:
    assert parse_if_match(header) == expected


@pytest.mark.parametrize(
    ("status", "http_status", "code"),
    [
        (WriteStatus.NOT_FOUND, 404, "playlist.not_found"),
        (WriteStatus.REVISION_CONFLICT, 409, "conflict.playlist_revision"),
        (WriteStatus.UNKNOWN_TRACK, 422, "playlist.unknown_track"),
        (WriteStatus.LIMIT_REACHED, 409, "playlist.limit_reached"),
    ],
)
def test_write_failures_map_to_the_documented_http_error(status, http_status, code) -> None:
    response = write_failure_response(status, "req-1")
    assert response.status_code == http_status
    assert json.loads(response.body)["code"] == code


def test_patch_with_only_description_null_clears_it_and_keeps_the_name() -> None:
    changes = clean_changes({"description"}, None, None)
    assert changes == PlaylistChanges(name=None, description=None, changes_description=True)


def test_patch_trims_the_name_and_rejects_empty_or_null_name() -> None:
    assert clean_changes({"name"}, "  Gym 2 ", None) == PlaylistChanges(name="Gym 2")
    assert clean_changes({"name"}, "   ", None) == "name"
    assert clean_changes({"name"}, None, None) == "name"


def test_patch_without_any_field_is_rejected() -> None:
    assert isinstance(clean_changes(set(), None, None), str)


def test_patch_rejects_a_description_with_a_control_character() -> None:
    assert clean_changes({"description"}, None, "a\nb") == "description"


@pytest.mark.parametrize(
    ("status", "http_status", "code"),
    [
        (WriteStatus.ALREADY_PRESENT, 409, "playlist.track_already_present"),
        (WriteStatus.ITEM_NOT_FOUND, 404, "playlist.item_not_found"),
        (WriteStatus.INDEX_OUT_OF_RANGE, 422, "playlist.index_out_of_range"),
    ],
)
def test_item_write_failures_map_to_the_documented_http_error(status, http_status, code) -> None:
    response = write_failure_response(status, "req-1")
    assert response.status_code == http_status
    assert json.loads(response.body)["code"] == code


def test_revision_response_carries_body_revision_and_etag() -> None:
    outcome = WriteOutcome(WriteStatus.OK, revision=8, item_id=UUID(int=5), position=23)
    response = revision_response(201, outcome, "req-1", {"item_id": str(UUID(int=5)), "position": 23})
    assert response.status_code == 201
    assert response.headers["etag"] == '"8"'
    assert json.loads(response.body) == {
        "item_id": str(UUID(int=5)),
        "position": 23,
        "revision": 8,
    }


def test_revision_response_turns_a_failed_outcome_into_its_error() -> None:
    response = revision_response(
        200, WriteOutcome(WriteStatus.REVISION_CONFLICT, revision=9), "req-1", {}
    )
    assert response.status_code == 409
    assert "etag" not in response.headers


@pytest.mark.parametrize("value", ["yes", "true", 1, 0, "1", None])
def test_allow_duplicate_only_accepts_a_real_boolean(value) -> None:
    from pydantic import ValidationError

    from melora.interfaces.http.routes.playlists import AddItemBody

    with pytest.raises(ValidationError):
        AddItemBody.model_validate({"track_id": str(UUID(int=1)), "allow_duplicate": value})
    assert AddItemBody.model_validate(
        {"track_id": str(UUID(int=1)), "allow_duplicate": True}
    ).allow_duplicate is True


@pytest.mark.parametrize("value", ["3", 3.0, 3.5, True, None])
def test_to_index_only_accepts_a_real_integer(value) -> None:
    from pydantic import ValidationError

    from melora.interfaces.http.routes.playlists import MoveItemBody

    with pytest.raises(ValidationError):
        MoveItemBody.model_validate({"to_index": value})
    assert MoveItemBody.model_validate({"to_index": 3}).to_index == 3


def test_empty_patch_has_its_own_detail_not_the_name_one() -> None:
    from melora.interfaces.http.routes.playlists import _empty_update_response

    response = _empty_update_response("req-1")
    detail = json.loads(response.body)["detail"]
    assert response.status_code == 422
    assert "al menos un campo" in detail and "name no es válido" not in detail


@pytest.mark.parametrize(
    "build",
    [
        lambda: revision_response(200, WriteOutcome(WriteStatus.OK), "r", {}),
        lambda: __import__(
            "melora.interfaces.http.routes.playlists", fromlist=["x"]
        )._outcome_summary_response(200, WriteOutcome(WriteStatus.OK), "r"),
    ],
)
def test_an_ok_outcome_missing_its_field_is_an_explicit_assertion_not_a_keyerror(build) -> None:
    with pytest.raises(AssertionError):
        build()
