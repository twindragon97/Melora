"""`track.album` es `null` cuando la pista no tiene `album_track` (ADR-0020 §1.1)."""

from __future__ import annotations

import uuid

from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.track_row import track_object_body


def _body(album_id: object | None, album_title: str | None) -> dict[str, object]:
    return track_object_body(
        track_id=uuid.uuid4(),
        title="Pista",
        artists=[],
        album_id=album_id,
        album_title=album_title,
        duration_ms=1000,
        variant={},
        variant_key="vk",
        shared_availability=TrackAvailability.AVAILABLE,
    )


def test_sin_album_emite_album_null() -> None:
    assert _body(None, None)["album"] is None


def test_con_album_emite_el_objeto_de_siempre() -> None:
    album_id = uuid.uuid4()
    assert _body(album_id, "Disco")["album"] == {
        "album_id": str(album_id),
        "title": "Disco",
        "artwork": None,
    }
