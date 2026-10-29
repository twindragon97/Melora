"""Filas de playlist sin pista y contrato §1.5 del detalle (M20 S2, U-S)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from melora.interfaces.http.list_bulk import NO_BULK
from melora.interfaces.http.routes.playlists import (
    playlist_detail_body,
    playlist_list_body,
    playlist_summary_body,
)
from melora.library import playlist_store
from melora.library.models import (
    ActiveImport,
    PlaylistDetail,
    PlaylistOrigin,
    PlaylistSummary,
    UnresolvedItemRecord,
    UnresolvedItemStatus,
)
from melora.library.playlist_store import unresolved_status_of

_CREATED = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
_EXTERNAL_ID = "37i9dQZF1DXcBWIGoYBM5M"


def _summary(**changes: object) -> PlaylistSummary:
    fields: dict[str, object] = {
        "id": UUID("00000000-0000-4000-8000-000000000001"),
        "name": "Importada",
        "description": None,
        "track_count": 0,
        "created_at": _CREATED,
        "updated_at": _CREATED,
        "revision": 3,
    }
    return PlaylistSummary(**{**fields, **changes})


def _unresolved(position: int, status: UnresolvedItemStatus, **changes: object):
    fields: dict[str, object] = {
        "item_id": UUID(int=0x100 + position),
        "position": position,
        "added_at": _CREATED,
        "resolution_id": UUID(int=0x200 + position),
        "status": status,
        "title": "Canción",
        "artists": ["Artista"],
        "album": None,
        "duration_ms": 215_000,
    }
    return UnresolvedItemRecord(**{**fields, **changes})


@pytest.mark.parametrize(
    ("resolution_state", "expected"),
    [
        ("queued", UnresolvedItemStatus.PENDING),
        ("transient_failure", UnresolvedItemStatus.PENDING),
        ("needs_choice", UnresolvedItemStatus.NEEDS_PICK),
        ("no_candidates", UnresolvedItemStatus.NOT_FOUND),
        ("insufficient_metadata", UnresolvedItemStatus.NOT_FOUND),
        ("dismissed", UnresolvedItemStatus.NOT_FOUND),
        ("expired", UnresolvedItemStatus.NOT_FOUND),
    ],
)
def test_resolution_state_maps_to_visible_status(
    resolution_state: str, expected: UnresolvedItemStatus
) -> None:
    assert unresolved_status_of(resolution_state) is expected


def test_unknown_state_is_not_found_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        assert unresolved_status_of("resolved_auto") is UnresolvedItemStatus.NOT_FOUND
    assert "resolved_auto" in caplog.text


def test_detail_lists_unresolved_rows_apart_with_one_based_positions() -> None:
    detail = PlaylistDetail(
        _summary(unresolved_count=3),
        [],
        [
            _unresolved(0, UnresolvedItemStatus.PENDING),
            _unresolved(2, UnresolvedItemStatus.NEEDS_PICK, album="Disco"),
            _unresolved(5, UnresolvedItemStatus.NOT_FOUND, duration_ms=None),
        ],
    )
    body = playlist_detail_body(detail, {}, {}, frozenset(), {}, NO_BULK)
    assert body["items"] == []
    unresolved = body["unresolved_items"]
    assert [row["position"] for row in unresolved] == [1, 3, 6]
    assert [row["status"] for row in unresolved] == ["pending", "needs_pick", "not_found"]
    assert unresolved[1]["album"] == "Disco"
    assert unresolved[2]["duration_ms"] is None
    assert set(unresolved[0]) == {
        "item_id",
        "added_at",
        "position",
        "resolution_id",
        "status",
        "title",
        "artists",
        "album",
        "duration_ms",
    }
    assert body["playlist"]["unresolved_count"] == 3
    assert body["playlist"]["track_count"] == 0
    assert body["playlist"]["total_duration_ms"] == 0


def test_plain_playlist_only_adds_neutral_keys() -> None:
    body = playlist_detail_body(PlaylistDetail(_summary(), []), {}, {}, frozenset(), {}, NO_BULK)
    assert body["unresolved_items"] == []
    assert body["active_import"] is None
    assert body["playlist"]["unresolved_count"] == 0
    assert body["playlist"]["origin"] is None


def test_origin_is_derived_from_the_external_id() -> None:
    origin = PlaylistOrigin(
        provider="spotify",
        external_id=_EXTERNAL_ID,
        imported_at=datetime(2026, 10, 29, 9, 30, tzinfo=UTC),
    )
    assert playlist_summary_body(_summary(origin=origin), [])["origin"] == {
        "provider": "spotify",
        "url": f"https://open.spotify.com/playlist/{_EXTERNAL_ID}",
        "imported_at": "2026-10-29T09:30:00.000000Z",
    }


def test_list_summaries_always_carry_origin_and_unresolved_count() -> None:
    (item,) = playlist_list_body([_summary(unresolved_count=4)])["items"]
    assert item["unresolved_count"] == 4
    assert "origin" in item


def test_active_import_is_exposed_with_its_progress() -> None:
    active = ActiveImport(id=UUID(int=9), state="resolving", pending=12, total=150)
    detail = PlaylistDetail(_summary(), [], [], active)
    body = playlist_detail_body(detail, {}, {}, frozenset(), {}, NO_BULK)
    assert body["active_import"] == {
        "id": str(UUID(int=9)),
        "state": "resolving",
        "pending": 12,
        "total": 150,
    }


def test_track_count_ignores_rows_without_a_track() -> None:
    # Las consultas son SQL: sin base, lo que se puede fijar aquí es que el recuento de
    # `track_count` filtra por pista y el de `unresolved_count` por su ausencia.
    columns = " ".join(playlist_store._SUMMARY_COLUMNS.split())
    assert "i.track_id IS NOT NULL) AS track_count" in columns
    assert "i.track_id IS NULL) AS unresolved_count" in columns
