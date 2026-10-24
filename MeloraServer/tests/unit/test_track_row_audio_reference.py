"""`audio` en la fila de pista (M17 P2, ADR-0011 §7.1, D-126), sin base de datos."""

from __future__ import annotations

import uuid

from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.availability import PlayableAsset, TrackAvailability
from melora.catalog.queries import AlbumDetail, AlbumTrack, VariantFields
from melora.identity.permissions import Permission
from melora.interfaces.http.routes.catalog import _track_list_item_body
from melora.interfaces.http.track_row import audio_reference
from tests.unit.user_state_helpers import EMPTY_USER_STATE

_ASSET_ID = uuid.uuid4()
_DURATION_MS_MEASURED = 208_409
_PLAYABLE_ASSET = PlayableAsset(
    asset_id=_ASSET_ID, duration_ms_measured=_DURATION_MS_MEASURED
)


def _track(
    availability: TrackAvailability, playable_asset: PlayableAsset | None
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
        playable_asset=playable_asset,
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
        pending_pick_track_ids=frozenset(),
        own_batch_items={},
        user_state=EMPTY_USER_STATE,
        user_is_paused=False,
    )
    return built.body


def test_la_referencia_lleva_el_asset_id_y_la_duracion_medida() -> None:
    assert audio_reference(_PLAYABLE_ASSET) == {
        "asset_id": str(_ASSET_ID),
        "duration_ms": _DURATION_MS_MEASURED,
    }


def test_sin_asset_la_referencia_es_null() -> None:
    assert audio_reference(None) is None


def test_la_duracion_servida_es_la_medida_no_un_valor_fijo() -> None:
    """Dos duraciones medidas distintas producen dos referencias distintas.

    Si la función ignorara `duration_ms_measured` y devolviera un valor
    cualquiera, esta prueba no lo detectaría comparando con una sola
    constante -- por eso compara dos assets con duraciones distintas entre sí.
    """
    otro_asset = PlayableAsset(asset_id=uuid.uuid4(), duration_ms_measured=292_883)

    assert audio_reference(_PLAYABLE_ASSET)["duration_ms"] == _DURATION_MS_MEASURED
    assert audio_reference(otro_asset)["duration_ms"] == 292_883


def test_la_fila_disponible_lleva_audio_con_duracion_medida_y_nunca_un_ticket() -> None:
    row = _row(_track(TrackAvailability.AVAILABLE, _PLAYABLE_ASSET))

    assert row["audio"] == {"asset_id": str(_ASSET_ID), "duration_ms": _DURATION_MS_MEASURED}
    assert "ticket" not in str(row)


def test_la_fila_sin_asset_lleva_audio_null_pero_la_clave_esta() -> None:
    row = _row(_track(TrackAvailability.METADATA_ONLY, None))

    assert "audio" in row
    assert row["audio"] is None
