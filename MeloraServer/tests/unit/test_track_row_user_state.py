"""`user_state` en la fila común (M10 S4a, `m10-saves.md` §2.2.4), sin base de datos."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from melora.interfaces.http.list_bulk import NO_BULK
from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import AlbumDetail, AlbumTrack, VariantFields
from melora.identity.permissions import Permission
from melora.interfaces.http.routes.catalog import _album_detail_body
from melora.interfaces.http.track_row import (
    RowAvailability,
    track_list_item_body,
    user_state_body,
)
from melora.library.models import TrackUserState
from tests.unit.user_state_helpers import EMPTY_USER_STATE

_LIKED_AT = datetime(2026, 10, 17, 9, 30, 15, 250000, tzinfo=UTC)


def _row(**overrides):  # type: ignore[no-untyped-def]
    arguments = {
        "item_id": "1-1",
        "position": 1,
        "track": {},
        "row_availability": RowAvailability.NOT_AVAILABLE,
        "playable_asset": None,
        "actions": [],
        "user_state": EMPTY_USER_STATE,
    }
    arguments.update(overrides)
    return track_list_item_body(**arguments)


def test_la_fila_emite_el_estado_del_solicitante() -> None:
    state = TrackUserState(is_liked=True, added_at=_LIKED_AT, in_library=True)

    assert _row(user_state=state)["user_state"] == {
        "is_liked": True,
        "in_library": True,
        "added_at": "2026-10-17T09:30:15.250000Z",
    }


def test_el_estado_vacio_es_el_de_antes() -> None:
    assert _row()["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}


def test_la_fecha_se_normaliza_a_utc() -> None:
    madrid = timezone(timedelta(hours=2))
    state = TrackUserState(
        is_liked=True, added_at=_LIKED_AT.astimezone(madrid), in_library=True
    )

    assert user_state_body(state)["added_at"] == "2026-10-17T09:30:15.250000Z"


def test_olvidar_el_estado_falla_en_vez_de_emitir_false() -> None:
    with pytest.raises(TypeError):
        track_list_item_body(  # type: ignore[call-arg]
            item_id="1-1",
            position=1,
            track={},
            row_availability=RowAvailability.NOT_AVAILABLE,
            playable_asset=None,
            actions=[],
        )


def _album_track(track_no: int) -> AlbumTrack:
    return AlbumTrack(
        id=uuid.uuid4(),
        title=f"Pista {track_no}",
        disc_no=1,
        track_no=track_no,
        duration_ms=180_000,
        variant=VariantFields(
            version_type="studio",
            explicitness="none",
            version_label="",
            remaster_year=None,
            is_official_audio=True,
        ),
        variant_key="studio",
        availability=TrackAvailability.METADATA_ONLY,
        playable_asset=None,
        artists=(),
    )


def test_cada_fila_del_album_lleva_el_estado_de_su_pista() -> None:
    liked, bare = _album_track(1), _album_track(2)
    album = AlbumDetail(
        id=uuid.uuid4(),
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=2,
        tracks=(liked, bare),
    )

    body = _album_detail_body(
        album,
        permissions=frozenset({Permission.PLAYBACK_USE}),
        own_acquisition_states=OwnTrackAcquisitionStates(
            active_job_states={}, previously_failed_track_ids=frozenset()
        ),
        pending_pick_track_ids=frozenset(),
        own_batch_items={},
        bulk_info=NO_BULK,
        user_states={
            liked.id: TrackUserState(is_liked=True, added_at=_LIKED_AT, in_library=True),
            bare.id: EMPTY_USER_STATE,
        },
        saved_at=None,
        user_is_paused=False,
    )

    first, second = body["items"]  # type: ignore[misc]
    assert first["user_state"]["is_liked"] is True
    assert second["user_state"]["is_liked"] is False


def test_una_pista_sin_estado_cargado_hace_fallar_el_album() -> None:
    track = _album_track(1)
    album = AlbumDetail(
        id=uuid.uuid4(),
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=1,
        tracks=(track,),
    )

    with pytest.raises(KeyError):
        _album_detail_body(
            album,
            permissions=frozenset(),
            own_acquisition_states=OwnTrackAcquisitionStates(
                active_job_states={}, previously_failed_track_ids=frozenset()
            ),
            pending_pick_track_ids=frozenset(),
            own_batch_items={},
            bulk_info=NO_BULK,
            user_states={},
            saved_at=None,
            user_is_paused=False,
        )
