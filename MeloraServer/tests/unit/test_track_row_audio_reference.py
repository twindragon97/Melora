"""`audio` en la fila de pista (M17 P2, ADR-0011 §7.1), sin base de datos."""

from __future__ import annotations

import uuid

from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import AlbumDetail, AlbumTrack, VariantFields
from melora.identity.permissions import Permission
from melora.interfaces.http.routes.catalog import _track_list_item_body
from melora.interfaces.http.track_row import audio_reference

_ASSET_ID = uuid.uuid4()


def _track(
    availability: TrackAvailability, audio_asset_id: uuid.UUID | None
) -> AlbumTrack:
    return AlbumTrack(
        id=uuid.uuid4(),
        title="Pista",
        disc_no=1,
        track_no=1,
        duration_ms=180_000,
        variant=VariantFields(
            version_type="studio",
            explicitness="none",
            version_label="",
            remaster_year=None,
            is_official_audio=True,
        ),
        variant_key="studio",
        availability=availability,
        audio_asset_id=audio_asset_id,
        artists=(),
    )


def _album(track: AlbumTrack) -> AlbumDetail:
    return AlbumDetail(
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


def _row(track: AlbumTrack) -> dict[str, object]:
    built = _track_list_item_body(
        track,
        _album(track),
        position=0,
        permissions=frozenset({Permission.PLAYBACK_USE}),
        own_acquisition_states=OwnTrackAcquisitionStates(
            active_job_states={}, previously_failed_track_ids=frozenset()
        ),
    )
    return built.body


def test_la_referencia_lleva_solo_el_asset_id() -> None:
    assert audio_reference(_ASSET_ID) == {"asset_id": str(_ASSET_ID)}


def test_sin_asset_la_referencia_es_null() -> None:
    assert audio_reference(None) is None


def test_la_fila_disponible_lleva_audio_y_nunca_un_ticket() -> None:
    row = _row(_track(TrackAvailability.AVAILABLE, _ASSET_ID))

    assert row["audio"] == {"asset_id": str(_ASSET_ID)}
    assert "ticket" not in str(row)


def test_la_fila_sin_asset_lleva_audio_null_pero_la_clave_esta() -> None:
    row = _row(_track(TrackAvailability.METADATA_ONLY, None))

    assert "audio" in row
    assert row["audio"] is None
