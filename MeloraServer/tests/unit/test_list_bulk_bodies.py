"""Cuerpos de lista de M14 S7b: playlist y álbum de catálogo (`active_bulk`, resumen)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from melora.acquisition.models import BulkSourceKind
from melora.interfaces.http.list_bulk import (
    NO_BULK,
    ListBulkInfo,
    album_source,
    external_album_source,
    liked_source,
    playlist_source,
)
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.track_row import (
    SERVED_ACTIONS,
    RowAvailability,
    available_actions,
    download_summary,
)
from melora.identity.permissions import Permission

_ALL_PERMISSIONS = frozenset(Permission)
_SUMMARY_KEYS = {"total", "available", "downloading", "queued", "needs_pick", "failed", "cancelled"}


def test_las_fuentes_de_cada_lista_usan_el_ref_del_servicio() -> None:
    playlist_id = uuid.uuid4()
    assert playlist_source(playlist_id) == (BulkSourceKind.PLAYLIST, str(playlist_id))
    assert album_source(playlist_id) == (BulkSourceKind.ALBUM, str(playlist_id))
    assert liked_source() == (BulkSourceKind.LIKED, "liked")
    assert external_album_source("MPREb_x") == (BulkSourceKind.EXTERNAL_ALBUM, "ytmusic:MPREb_x")


def test_count_cancelled_cuenta_por_pista_o_por_video() -> None:
    track_id = uuid.uuid4()
    info = ListBulkInfo(None, frozenset({track_id}), frozenset({"vid"}))
    sin = RowAvailability.NOT_AVAILABLE
    rows = [
        (track_id, None, sin),
        (uuid.uuid4(), "vid", sin),
        (None, "otro", sin),
        (uuid.uuid4(), None, sin),
    ]
    assert info.count_cancelled(rows) == 2
    assert NO_BULK.count_cancelled(rows) == 0


def test_count_cancelled_no_se_solapa_con_otro_contador() -> None:
    """F5 R1c-M2: una fila cancelada que ya no es `not_available` cuenta en su
    contador, no otra vez en `cancelled`."""
    track_id = uuid.uuid4()
    info = ListBulkInfo(None, frozenset({track_id}), frozenset({"vid"}))
    for availability in RowAvailability:
        expected = 1 if availability is RowAvailability.NOT_AVAILABLE else 0
        assert info.count_cancelled([(track_id, None, availability)]) == expected
        assert info.count_cancelled([(None, "vid", availability)]) == expected
    states = [RowAvailability.AVAILABLE, RowAvailability.QUEUED, RowAvailability.NOT_AVAILABLE]
    cancelled = info.count_cancelled([(track_id, None, state) for state in states])
    summary = download_summary(states, cancelled=cancelled)
    others = ("available", "downloading", "queued", "needs_pick", "failed")
    assert sum(summary[key] for key in others) + summary["cancelled"] <= summary["total"]


def test_fila_solo_de_lote_no_anuncia_cancel_own_request() -> None:
    for availability in (RowAvailability.QUEUED, RowAvailability.MATCHING):
        con_job = available_actions(
            availability, permissions=_ALL_PERMISSIONS, served_actions=SERVED_ACTIONS
        )
        sin_job = available_actions(
            availability,
            permissions=_ALL_PERMISSIONS,
            served_actions=SERVED_ACTIONS,
            has_own_active_job=False,
        )
        assert "cancel_own_request" in con_job
        assert "cancel_own_request" not in sin_job
        assert "like" in sin_job and "add_to_playlist" in sin_job


def test_la_playlist_lleva_active_bulk_y_resumen_con_una_fila_por_item() -> None:
    from melora.interfaces.http.routes.playlists import playlist_detail_body
    from tests.unit.test_playlists_route_bodies import _SUMMARY  # noqa: PLC0415
    from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
    from melora.catalog.availability import TrackAvailability
    from melora.library.models import TrackUserState
    from melora.library.models import PlaylistDetail, PlaylistItemRecord

    track_id = uuid.uuid4()
    track = LocalTrackMetadata(
        track_id=track_id,
        title="t",
        duration_ms=1000,
        variant={},
        variant_key="v",
        album_id=None,
        album_title=None,
        artists=(),
        shared_availability=TrackAvailability.METADATA_ONLY,
    )
    records = [
        PlaylistItemRecord(
            item_id=uuid.uuid4(), track_id=track_id, position=i, added_at=_SUMMARY.created_at
        )
        for i in range(2)
    ]
    state = TrackUserState(is_liked=False, added_at=None, in_library=False)
    info = ListBulkInfo({"id": "b", "state": "in_progress"}, frozenset({track_id}), frozenset())
    body = playlist_detail_body(
        PlaylistDetail(_SUMMARY, records),
        {track_id: track},
        {track_id: TrackProjection(RowAvailability.QUEUED, None, has_own_active_job=False)},
        frozenset(),
        {track_id: state},
        info,
    )
    assert body["track_list"]["supports_bulk_download"] is True
    assert body["active_bulk"] == {"id": "b", "state": "in_progress"}
    assert set(body["download_summary"]) == _SUMMARY_KEYS
    assert body["download_summary"]["total"] == 2
    assert body["download_summary"]["queued"] == 2
    # F5 R1c-M2: las dos filas cancelaron un item pero hoy están `queued`: cuentan en
    # `queued` y no otra vez en `cancelled` (antes: 2).
    assert body["download_summary"]["cancelled"] == 0
    # §19.1: estado sólo de lote, sin job propio: la fila no anuncia cancelar.
    assert "cancel_own_request" not in body["items"][0]["row"]["available_actions"]


def test_el_album_de_catalogo_usa_pick_e_item_de_lote_y_conserva_track_list() -> None:
    from melora.acquisition.service import OwnTrackAcquisitionStates
    from melora.catalog.queries import AlbumDetail
    from melora.interfaces.http.routes.catalog import _album_detail_body
    from tests.unit.test_track_row_user_state import _album_track
    from tests.unit.user_state_helpers import EMPTY_USER_STATE

    picked, deferred, cancelled = _album_track(1), _album_track(2), _album_track(3)
    album = AlbumDetail(
        id=uuid.uuid4(),
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=3,
        tracks=(picked, deferred, cancelled),
    )
    body = _album_detail_body(
        album,
        permissions=_ALL_PERMISSIONS,
        own_acquisition_states=OwnTrackAcquisitionStates(
            active_job_states={}, previously_failed_track_ids=frozenset()
        ),
        pending_pick_track_ids=frozenset({picked.id}),
        own_batch_items={deferred.id: [("deferred", "quota")]},
        bulk_info=ListBulkInfo(
            {"id": "b", "state": "in_progress"}, frozenset({cancelled.id}), frozenset()
        ),
        user_states={t.id: EMPTY_USER_STATE for t in (picked, deferred, cancelled)},
        saved_at=None,
        user_is_paused=False,
    )

    assert body["track_list"] == {
        "kind": "album",
        "id": str(album.id),
        "supports_bulk_download": True,
        "revision": None,
    }
    assert body["active_bulk"] == {"id": "b", "state": "in_progress"}
    availability = [row["availability"] for row in body["items"]]
    assert availability == ["needs_pick", "queued", "not_available"]
    assert body["download_summary"] == {
        "total": 3,
        "available": 0,
        "downloading": 0,
        "queued": 1,
        "needs_pick": 1,
        "failed": 0,
        "cancelled": 1,
    }
    # §19.1: la fila `queued` viene sólo del item de lote.
    assert "cancel_own_request" not in body["items"][1]["available_actions"]


def _detalle_de_album_vacio(browse_id: str | None) -> dict[str, object]:
    from melora.acquisition.service import OwnTrackAcquisitionStates
    from melora.catalog.queries import AlbumDetail
    from melora.interfaces.http.routes.catalog import _album_detail_body

    album = AlbumDetail(
        id=uuid.uuid4(),
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=0,
        tracks=(),
    )
    return _album_detail_body(
        album,
        permissions=_ALL_PERMISSIONS,
        own_acquisition_states=OwnTrackAcquisitionStates(
            active_job_states={}, previously_failed_track_ids=frozenset()
        ),
        pending_pick_track_ids=frozenset(),
        own_batch_items={},
        bulk_info=ListBulkInfo(None, frozenset(), frozenset()),
        user_states={},
        saved_at=None,
        user_is_paused=False,
        browse_id=browse_id,
    )


def test_el_album_copia_emite_browse_id_en_el_detalle() -> None:
    assert _detalle_de_album_vacio("MPREb_copia")["browse_id"] == "MPREb_copia"


def test_el_album_que_no_es_copia_no_emite_la_clave_browse_id() -> None:
    assert "browse_id" not in _detalle_de_album_vacio(None)
