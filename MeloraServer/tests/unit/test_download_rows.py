"""`interfaces/http/download_rows.py` y el cuerpo de `GET /me/downloads` (M14 S8).

Puro, sin base: la precedencia, cada fuente por separado, la fila externa con
`display_snapshot` y sin `track`, y que las once claves heredadas siguen igual.
El SQL contra datos reales es de S8-IT.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import (
    BulkDeferredReason,
    RequesterState,
    BulkFailureClass,
    BulkItemState,
    JobPhase,
    JobState,
)
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.interfaces.http.download_rows import (
    DownloadRowState,
    merge_download_rows,
)
from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.routes.downloads import _download_list_row_body
from melora.interfaces.http.track_row import (
    RowAvailability,
    RowAvailabilityInputs,
    derive_row_availability,
    own_batch_item_phase,
    own_job_phase,
    strongest_batch_item_phase,
)
from melora.matching.store import OpenPick

_TRACK = uuid.uuid4()
_OTHER_TRACK = uuid.uuid4()
_RESOLUTION = uuid.uuid4()
_DATE = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)

#: Las once claves que el cliente instalado ya parsea. No se quita ninguna.
_LEGACY_KEYS = {
    "job_id", "track_id", "variant_key", "state", "phase", "bytes_done",
    "bytes_total", "percent", "speed_bps", "eta_s", "failure_reason",
}


def _job(
    state: JobState = JobState.QUEUED,
    *,
    track_id: uuid.UUID = _TRACK,
    phase: JobPhase | None = None,
    bytes_done: int = 0,
    bytes_total: int | None = None,
) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=uuid.uuid4(), track_id=track_id, variant_key="studio", state=state,
        phase=phase, bytes_done=bytes_done, bytes_total=bytes_total, failure_reason=None,
        requester_state=RequesterState.ACTIVE,
    )


def _item(
    state: BulkItemState,
    *,
    track_id: uuid.UUID | None = _TRACK,
    deferred_reason: BulkDeferredReason | None = None,
    failure_class: BulkFailureClass | None = None,
    external_video_id: str | None = None,
    snapshot: dict[str, object] | None = None,
    resolution_id: uuid.UUID | None = None,
) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=uuid.uuid4(), position=0, track_id=track_id,
        variant_key="studio" if track_id else None, external_video_id=external_video_id,
        display_snapshot=snapshot or {}, job_id=None, resolution_id=resolution_id,
        state=state, deferred_reason=deferred_reason, failure_class=failure_class,
        attempts=0, next_attempt_at=None, created_at=_DATE, resolved_at=None,
    )


def _merge(**sources):
    return merge_download_rows(
        **{"live_jobs": [], "batch_items": [], "open_picks": [], "failed_jobs": [], **sources}
    )


# --- cada fuente sola -------------------------------------------------------


def test_job_vivo_proyecta_la_fase_con_el_mapeo_existente() -> None:
    rows = _merge(
        live_jobs=[
            _job(JobState.RESOLVING, track_id=uuid.uuid4()),
            _job(JobState.PAUSED, track_id=uuid.uuid4()),
            _job(JobState.VALIDATING, track_id=uuid.uuid4()),
        ]
    )
    assert [row.row_state for row in rows] == [
        DownloadRowState.MATCHING, DownloadRowState.QUEUED, DownloadRowState.DOWNLOADING,
    ]


def test_items_diferidos_y_needs_pick_y_failed() -> None:
    cases = [
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA), "queued"),
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.DAILY_CAP), "queued"),
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY), "matching"),
        (
            _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.MATERIALIZATION),
            "matching",
        ),
        (_item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION), "needs_pick"),
        (_item(BulkItemState.FAILED, failure_class=BulkFailureClass.NO_MATCH), "failed"),
    ]
    for item, expected in cases:
        (row,) = _merge(batch_items=[item])
        assert row.row_state.value == expected


def test_item_activo_o_cumplido_no_produce_fila() -> None:
    assert _merge(batch_items=[_item(BulkItemState.ACTIVE), _item(BulkItemState.FULFILLED)]) == []


def test_pick_abierto_lleva_resolution_id() -> None:
    (row,) = _merge(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)])
    assert row.row_state is DownloadRowState.NEEDS_PICK
    assert row.resolution_id == _RESOLUTION
    assert row.job is None


def test_item_needs_pick_lleva_resolution_id() -> None:
    (row,) = _merge(batch_items=[_item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION)])
    assert row.resolution_id == _RESOLUTION


def test_fallo_de_job_separa_failure_reason_y_failure_class() -> None:
    failed = FailedJob(replace(_job(JobState.FAILED), failure_reason="boom"), "poison")
    (row,) = _merge(failed_jobs=[failed])
    assert row.row_state is DownloadRowState.FAILED
    body = _download_list_row_body(row, {})
    assert body["failure_reason"] == "boom"
    assert body["failure_class"] == "poison"


def test_fallo_de_item_lleva_failure_class() -> None:
    (row,) = _merge(
        batch_items=[_item(BulkItemState.FAILED, failure_class=BulkFailureClass.PROVIDER_EXHAUSTED)]
    )
    body = _download_list_row_body(row, {})
    assert body["failure_class"] == "provider_exhausted"
    assert body["failure_reason"] is None


# --- precedencia y deduplicado ---------------------------------------------


def test_precedencia_unica_de_las_listas_pick_job_diferido_fallo() -> None:
    """Misma precedencia que `derive_row_availability` (F5 R1c-H2, m14 §19.2)."""
    ladder = [
        ("needs_pick", dict(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)])),
        ("downloading", dict(live_jobs=[_job(JobState.DOWNLOADING)])),
        ("queued_job", dict(live_jobs=[_job(JobState.QUEUED)])),
        ("matching_job", dict(live_jobs=[_job(JobState.RESOLVING)])),
        (
            "matching_deferred",
            dict(
                batch_items=[
                    _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY)
                ]
            ),
        ),
        (
            "queued_deferred",
            dict(
                batch_items=[
                    _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)
                ]
            ),
        ),
        ("failed", dict(failed_jobs=[FailedJob(_job(JobState.FAILED), "poison")])),
    ]
    expected_state = {
        "needs_pick": DownloadRowState.NEEDS_PICK,
        "downloading": DownloadRowState.DOWNLOADING,
        "queued_job": DownloadRowState.QUEUED,
        "matching_job": DownloadRowState.MATCHING,
        "matching_deferred": DownloadRowState.MATCHING,
        "queued_deferred": DownloadRowState.QUEUED,
        "failed": DownloadRowState.FAILED,
    }
    for position, (winner, _) in enumerate(ladder):
        combined: dict[str, list] = {}
        for _, values_by_name in ladder[position:]:
            for name, values in values_by_name.items():
                combined.setdefault(name, []).extend(values)
        (row,) = _merge(**combined)
        assert row.row_state is expected_state[winner], winner


def test_el_job_vivo_gana_al_diferido_aunque_el_diferido_sea_matching() -> None:
    """Job en cola frente a un diferido `identity` de otro lote: la lista decía
    `queued` y Downloads, que ordenaba por estado, `queued` también; pero un job
    `matching` frente a un diferido `quota` daba `queued` en Downloads y
    `matching` en la lista."""
    (row,) = _merge(
        live_jobs=[_job(JobState.RESOLVING)],
        batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)],
    )
    assert row.row_state is DownloadRowState.MATCHING
    assert row.job is not None


def test_needs_pick_gana_a_un_job_vivo_o_a_un_diferido_de_otro_lote() -> None:
    """Antes Downloads decía `queued`/`downloading` donde la lista decía `needs_pick`."""
    pick = _item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION)
    quota = _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)
    for sources in (
        dict(live_jobs=[_job(JobState.DOWNLOADING)], batch_items=[pick]),
        dict(batch_items=[quota, pick]),
    ):
        (row,) = _merge(**sources)
        assert row.row_state is DownloadRowState.NEEDS_PICK


def test_awaiting_pick_es_needs_pick_en_downloads_y_en_la_lista() -> None:
    (row,) = _merge(live_jobs=[_job(JobState.AWAITING_PICK)])
    assert row.row_state is DownloadRowState.NEEDS_PICK
    assert row.job is not None
    inputs = RowAvailabilityInputs(
        shared_availability=TrackAvailability.METADATA_ONLY,
        has_own_pending_pick=False,
        own_active_job_phase=own_job_phase(JobState.AWAITING_PICK),
        own_last_attempt_failed=False,
    )
    assert derive_row_availability(inputs) is RowAvailability.NEEDS_PICK
    # El job sigue vivo: la fila conserva `cancel_own_request` (m14 §19.1).
    assert own_job_phase(JobState.AWAITING_PICK) is not None


def test_las_dos_proyecciones_coinciden_en_las_combinaciones_en_conflicto() -> None:
    """Mismas entradas, mismo estado en `derive_row_availability` y en `merge_download_rows`."""
    deferred_identity = _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY)
    deferred_quota = _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)
    needs_pick = _item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION)
    failed = _item(BulkItemState.FAILED, failure_class=BulkFailureClass.NO_MATCH)
    cases = [
        (JobState.DOWNLOADING, [needs_pick]),
        (JobState.QUEUED, [needs_pick]),
        (JobState.QUEUED, [deferred_identity]),
        (JobState.REQUESTED, [deferred_quota]),
        (JobState.AWAITING_PICK, [deferred_quota]),
        (JobState.PAUSED, [failed]),
        (None, [deferred_quota, deferred_identity]),
        (None, [failed, deferred_quota]),
        (None, [needs_pick, failed, deferred_quota]),
        (None, [failed]),
    ]
    for job_state, items in cases:
        phases = [own_batch_item_phase(i.state.value, _reason(i)) for i in items]
        list_state = derive_row_availability(
            RowAvailabilityInputs(
                shared_availability=TrackAvailability.METADATA_ONLY,
                has_own_pending_pick=False,
                own_active_job_phase=own_job_phase(job_state),
                own_last_attempt_failed=False,
                own_batch_item_phase=strongest_batch_item_phase(
                    [phase for phase in phases if phase is not None]
                ),
            )
        )
        (row,) = _merge(
            live_jobs=[] if job_state is None else [_job(job_state)], batch_items=items
        )
        assert row.row_state.value == list_state.value, (job_state, items)


def _reason(item: BulkItemSnapshot) -> str | None:
    return None if item.deferred_reason is None else item.deferred_reason.value


def test_una_pista_distinta_o_variante_distinta_no_se_funde() -> None:
    rows = _merge(live_jobs=[_job(track_id=_TRACK), _job(track_id=_OTHER_TRACK)])
    assert len(rows) == 2


def test_externas_se_deduplican_por_external_video_id() -> None:
    first = _item(
        BulkItemState.FAILED, track_id=None, external_video_id="vid",
        failure_class=BulkFailureClass.NO_MATCH,
    )
    second = _item(
        BulkItemState.DEFERRED, track_id=None, external_video_id="vid",
        deferred_reason=BulkDeferredReason.MATERIALIZATION,
    )
    (row,) = _merge(batch_items=[first, second])
    assert row.row_state is DownloadRowState.MATCHING


# --- cuerpo -----------------------------------------------------------------


def test_fila_externa_lleva_display_snapshot_y_nunca_track() -> None:
    snapshot = {"title": "Song", "artists": ["A"], "duration_ms": 1000, "thumbnail": None}
    (row,) = _merge(
        batch_items=[
            _item(
                BulkItemState.DEFERRED, track_id=None, external_video_id="vid", snapshot=snapshot,
                deferred_reason=BulkDeferredReason.MATERIALIZATION,
            )
        ]
    )
    body = _download_list_row_body(row, {})
    assert "track" not in body
    assert body["display_snapshot"] == {**snapshot, "artwork": None}
    assert body["external_video_id"] == "vid"
    assert body["track_id"] is None
    assert body["row_state"] == "matching"
    assert _LEGACY_KEYS <= body.keys()


def test_fila_interna_sin_metadatos_lleva_display_snapshot_null() -> None:
    (row,) = _merge(
        batch_items=[
            _item(
                BulkItemState.DEFERRED, snapshot={"title": "x"},
                deferred_reason=BulkDeferredReason.QUOTA,
            )
        ]
    )
    body = _download_list_row_body(row, {})
    assert "track" not in body
    assert body["display_snapshot"] is None
    assert body["track_id"] == str(_TRACK)


def test_fila_con_job_conserva_exactamente_las_claves_y_valores_heredados() -> None:
    snapshot = _job(JobState.DOWNLOADING, phase=JobPhase.FETCHING, bytes_done=50, bytes_total=200)
    (row,) = _merge(live_jobs=[snapshot])
    body = _download_list_row_body(row, {})
    legacy = {key: body[key] for key in _LEGACY_KEYS}
    assert legacy == {
        "job_id": str(snapshot.job_id),
        "track_id": str(_TRACK),
        "variant_key": "studio",
        "state": "downloading",
        "phase": "fetching",
        "bytes_done": 50,
        "bytes_total": 200,
        "percent": 25.0,
        "speed_bps": None,
        "eta_s": None,
        "failure_reason": None,
    }
    assert set(body) - _LEGACY_KEYS == {
        "row_state", "resolution_id", "external_video_id", "display_snapshot", "failure_class",
        "attempt", "progress_seq", "queue_position", "reprioritizable", "queue_wait", "bulk_id",
    }


def test_state_heredado_de_filas_sin_job_es_una_cadena_de_jobstate() -> None:
    cases = [
        (dict(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)]), "awaiting_pick"),
        (
            dict(batch_items=[_item(BulkItemState.FAILED, failure_class=BulkFailureClass.NO_MATCH)]),
            "failed",
        ),
    ]
    for sources, expected in cases:
        (row,) = _merge(**sources)
        assert _download_list_row_body(row, {})["state"] == expected


# --- external_video_id junto a track_id (M19 S8a) -----------------------------


def test_item_con_pista_que_vino_de_un_resultado_externo_lleva_su_video_id() -> None:
    rows = _merge(
        batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA, external_video_id="vid-1", snapshot={"t": "x"})]
    )
    assert len(rows) == 1
    assert rows[0].track_id == _TRACK
    assert rows[0].external_video_id == "vid-1"
    assert rows[0].display_snapshot is None  # el snapshot sigue siendo solo de externas
    assert _key(rows[0]) == ("track", _TRACK, "studio")


def test_job_ganador_hereda_el_video_id_del_item_de_la_misma_pista() -> None:
    rows = _merge(
        live_jobs=[_job(JobState.DOWNLOADING)],
        batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA, external_video_id="vid-1")],
    )
    assert len(rows) == 1
    assert rows[0].job is not None
    assert rows[0].external_video_id == "vid-1"


def test_fila_sin_pista_sigue_siendo_external() -> None:
    rows = _merge(
        batch_items=[
            _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA, track_id=None, external_video_id="vid-2", snapshot={"t": "y"})
        ]
    )
    assert rows[0].track_id is None
    assert rows[0].external_video_id == "vid-2"
    assert _key(rows[0]) == ("external", "vid-2")


def test_pista_sin_video_id_conocido_no_lo_inventa() -> None:
    rows = _merge(live_jobs=[_job(JobState.QUEUED)])
    assert rows[0].external_video_id is None


# --- X10: el vid sobrevive a la materializacion del item --------------------


def test_job_de_item_materializado_lleva_el_video_id_sembrado() -> None:
    # El item pasa a `active`: ya no se lista, pero su vid se conserva en la siembra.
    rows = _merge(
        live_jobs=[_job(JobState.QUEUED)],
        batch_items=[_item(BulkItemState.ACTIVE, external_video_id="vid-1")],
        video_ids_by_track={(_TRACK, "studio"): "vid-1"},
    )
    assert len(rows) == 1
    assert rows[0].job is not None
    assert rows[0].external_video_id == "vid-1"
    assert _key(rows[0]) == ("track", _TRACK, "studio")


def test_sin_item_externo_el_job_sigue_sin_video_id() -> None:
    rows = _merge(
        live_jobs=[_job(JobState.QUEUED)],
        video_ids_by_track={(_OTHER_TRACK, "studio"): "vid-9"},
    )
    assert rows[0].external_video_id is None


def test_el_video_id_de_un_item_listado_gana_a_la_siembra() -> None:
    rows = _merge(
        live_jobs=[_job(JobState.DOWNLOADING)],
        batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA, external_video_id="vid-listado")],
        video_ids_by_track={(_TRACK, "studio"): "vid-sembrado"},
    )
    assert rows[0].external_video_id == "vid-listado"


def test_la_siembra_con_dos_vids_es_determinista_gana_el_active_y_luego_el_mas_reciente() -> None:
    # X13: antes ordenaba solo por (created_at, id); ahora el item `active` va el
    # ultimo (gana) y el filtro por usuario, lote cancelado y pistas se conserva.
    from melora.acquisition import bulk_store

    sql = str(bulk_store._LIST_OWN_VIDEO_IDS_BY_TRACK_SQL)
    assert "ORDER BY (item.state = 'active'), item.created_at, item.id" in sql
    assert "b.user_id = :user_id" in sql
    assert "b.state <> 'cancelled'" in sql
    assert "item.track_id IN" in sql


class _Result:
    def __init__(self, rows) -> None:
        self._rows = rows

    def all(self):
        return self._rows


class _RecordingConnection:
    def __init__(self, rows) -> None:
        self._rows = rows
        self.calls: list[dict] = []

    async def execute(self, statement, params):
        self.calls.append(params)
        return _Result(self._rows)


def _vid_row(track_id, variant_key, video_id):
    from types import SimpleNamespace

    return SimpleNamespace(track_id=track_id, variant_key=variant_key, external_video_id=video_id)


def _read_vids(connection, keys):
    import asyncio

    from melora.acquisition import bulk_store

    return asyncio.run(
        bulk_store.read_own_video_ids_by_track(connection, user_id=_USER, keys=keys)  # type: ignore[arg-type]
    )


def test_read_own_video_ids_by_track_gana_la_ultima_fila_por_pista() -> None:
    connection = _RecordingConnection(
        [_vid_row(_TRACK, "studio", "vid-viejo"), _vid_row(_TRACK, "studio", "vid-nuevo")]
    )
    result = _read_vids(connection, {(_TRACK, "studio")})
    assert result == {(_TRACK, "studio"): "vid-nuevo"}
    assert connection.calls == [{"user_id": _USER, "track_ids": [_TRACK]}]


def test_read_own_video_ids_by_track_sin_claves_no_consulta() -> None:
    class _FailingConnection:
        async def execute(self, statement, params):
            raise AssertionError("no debe consultar con claves vacias")

    assert _read_vids(_FailingConnection(), set()) == {}


def test_read_own_video_ids_by_track_solo_devuelve_las_claves_pedidas() -> None:
    connection = _RecordingConnection(
        [
            _vid_row(_TRACK, "studio", "vid-pedido"),
            _vid_row(_TRACK, "live", "vid-otra-variante"),
            _vid_row(_OTHER_TRACK, "studio", "vid-otra-pista"),
        ]
    )
    result = _read_vids(connection, {(_TRACK, "studio")})
    assert result == {(_TRACK, "studio"): "vid-pedido"}
    assert connection.calls[0]["track_ids"] == [_TRACK]


def test_read_own_video_ids_by_track_el_orden_del_sql_pone_el_active_ultimo() -> None:
    # El Python se queda con la ultima fila; que el item `active` sea el ultimo
    # depende del ORDER BY, fijado en la prueba de la consulta. Aqui se fija
    # que Python respeta el orden recibido.
    connection = _RecordingConnection(
        [_vid_row(_TRACK, "studio", "vid-reciente-no-active"), _vid_row(_TRACK, "studio", "vid-active")]
    )
    assert _read_vids(connection, {(_TRACK, "studio")}) == {(_TRACK, "studio"): "vid-active"}


def test_video_id_lookup_keys_une_las_fuentes() -> None:
    from types import SimpleNamespace

    from melora.acquisition import bulk_store

    first = SimpleNamespace(track_id=_TRACK, variant_key="studio")
    second = SimpleNamespace(track_id=_OTHER_TRACK, variant_key="live")
    assert bulk_store.video_id_lookup_keys([first], [first, second], []) == {
        (_TRACK, "studio"),
        (_OTHER_TRACK, "live"),
    }


_USER = uuid.uuid4()


def _key(row) -> tuple:
    from melora.interfaces.http.download_rows import _key as row_key

    return row_key(row.track_id, row.variant_key, row.external_video_id)


# --- V0: bulk_id en filas con job ---------------------------------------------


def _job_in_batch(bulk_id: uuid.UUID | None, **overrides) -> OwnDownloadSnapshot:
    return replace(
        _job(JobState.QUEUED, track_id=uuid.uuid4()),
        eff_bulk_id=bulk_id,
        is_rotatable=bulk_id is not None,
        **overrides,
    )


def test_fila_con_job_rotable_lleva_el_lote_que_gobierna_su_rango() -> None:
    batch = uuid.uuid4()
    (row,) = _merge(live_jobs=[_job_in_batch(batch)])
    assert row.is_reprioritizable is True
    assert row.bulk_id == batch


def test_fila_con_job_suelta_pausada_o_no_en_cola_lleva_bulk_id_nulo() -> None:
    batch = uuid.uuid4()
    loose = replace(_job_in_batch(batch), is_rotatable=False)
    paused = _job_in_batch(batch, requester_state=RequesterState.PAUSED)
    downloading = replace(
        _job_in_batch(batch), state=JobState.DOWNLOADING, phase=JobPhase.FETCHING
    )
    for snapshot in (loose, paused, downloading):
        (row,) = _merge(live_jobs=[snapshot])
        assert row.is_reprioritizable is False
        assert row.bulk_id is None


def test_item_matching_se_puede_subir_y_lleva_su_lote_sin_posicion() -> None:
    for reason in (BulkDeferredReason.IDENTITY, BulkDeferredReason.MATERIALIZATION):
        item = _item(BulkItemState.DEFERRED, deferred_reason=reason)
        (row,) = _merge(batch_items=[item])
        assert row.row_state is DownloadRowState.MATCHING
        assert row.is_reprioritizable is True
        assert row.bulk_id == item.bulk_id
        assert row.queue_position is None


def test_item_matching_externo_sin_pista_expone_external_video_id_y_rota() -> None:
    item = _item(
        BulkItemState.DEFERRED,
        track_id=None,
        deferred_reason=BulkDeferredReason.IDENTITY,
        external_video_id="abcdefghijk",
    )
    (row,) = _merge(batch_items=[item])
    assert (row.track_id, row.external_video_id) == (None, "abcdefghijk")
    assert row.is_reprioritizable is True
    assert row.bulk_id == item.bulk_id


def test_item_matching_de_usuario_en_pausa_no_se_puede_subir() -> None:
    item = replace(
        _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY),
        owner_paused=True,
    )
    (row,) = _merge(batch_items=[item])
    assert row.is_reprioritizable is False


def test_item_diferido_conserva_su_lote() -> None:
    item = _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)
    (row,) = _merge(batch_items=[item])
    assert row.bulk_id == item.bulk_id
