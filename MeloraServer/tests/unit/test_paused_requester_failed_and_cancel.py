"""M15 S7b3: solicitud `paused` sobre un job `failed` (D-238) y cancelar «Paused by you» (D3-A-H.1).

Sin base real. Que `attach_requester` deje la solicitud en `active` lo hace el
SQL (`DO UPDATE SET state = 'active'`); aquí se fija que el camino de «Try
again» pasa por él y que el SQL conserva ese contrato.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.acquisition import bulk_store, store
from melora.acquisition import service as service_module
from melora.acquisition.models import (
    RequesterOrigin,
    RequesterState,
    JobState,
    is_paused_by_you,
)
from melora.acquisition.service import (
    AcquisitionService,
    EnsureOutcome,
    OnFailedPolicy,
    WithdrawOutcome,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.catalog.availability import TrackAvailability
from melora.identity.permissions import Permission
from melora.interfaces.http.download_rows import DownloadRowState, merge_download_rows
from melora.interfaces.http.routes.downloads import _download_body, _download_list_row_body
from melora.interfaces.http.track_row import RowAvailability, available_actions
from tests.unit.test_downloads_routes import (
    _JOB_ID,
    _app,
    _client,
    _FakeAcquisitionService,
)

_TRACK = uuid.uuid4()
_VARIANT_KEY = "audio"
_VISIBLE_PAUSED_STATES = {JobState.QUEUED, JobState.DOWNLOADING, JobState.VALIDATING}


def _failed_snapshot() -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=uuid.uuid4(), track_id=_TRACK, variant_key="studio", state=JobState.FAILED,
        phase=None, bytes_done=10, bytes_total=100, failure_reason="boom",
        requester_state=RequesterState.PAUSED,
    )


# --- Prioridad 1 (D-238): Failed visible ---------------------------------------


@pytest.mark.parametrize("job_state", [s for s in JobState if s not in _VISIBLE_PAUSED_STATES])
def test_la_proyeccion_no_esconde_ningun_estado_fuera_de_los_tres(job_state: JobState) -> None:
    assert not is_paused_by_you(RequesterState.PAUSED, job_state)


def test_job_failed_con_solicitud_pausada_se_ve_failed_en_cuerpo_y_fila() -> None:
    snapshot = _failed_snapshot()

    body = _download_body(snapshot)
    assert body["state"] == "failed"
    assert body["failure_reason"] == "boom"

    (row,) = merge_download_rows(
        live_jobs=[], batch_items=[], open_picks=[],
        failed_jobs=[FailedJob(snapshot=snapshot, failure_class="transient")],
    )
    assert row.row_state is DownloadRowState.FAILED
    assert row.is_paused_by_you is False
    list_body = _download_list_row_body(row, {})
    assert list_body["row_state"] == "failed"
    assert list_body["state"] == "failed"
    assert list_body["failure_reason"] == "boom"


def test_la_fila_failed_lleva_try_again_en_la_tabla_sin_depender_de_la_pausa() -> None:
    # `try_again` no está en SERVED_ACTIONS a propósito (se pide con
    # `on_failed=retry`); aquí se fija que, servido, la fila FAILED lo lleva.
    actions = available_actions(
        RowAvailability.FAILED,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
        served_actions=frozenset({"try_again"}),
    )
    assert actions == ("try_again",)


def _patch_pipeline_with_paused_failure(
    monkeypatch: pytest.MonkeyPatch, previous_job_id: uuid.UUID
) -> None:
    monkeypatch.setattr(store, "track_variant_key", AsyncMock(return_value=_VARIANT_KEY))
    monkeypatch.setattr(service_module, "lock_live_track_id", AsyncMock(return_value=_TRACK))
    monkeypatch.setattr(
        service_module.matching_store, "confirmed_identity_of", AsyncMock(return_value=MagicMock())
    )
    monkeypatch.setattr(
        service_module,
        "load_track_availability",
        AsyncMock(return_value={_TRACK: TrackAvailability.METADATA_ONLY}),
    )
    # El job está `failed`: no hay job vivo ni, por tanto, solicitante vivo.
    monkeypatch.setattr(store, "find_live_job", AsyncMock(return_value=None))
    monkeypatch.setattr(store, "find_live_requester_state", AsyncMock(return_value=None))
    monkeypatch.setattr(
        store, "find_previous_failure",
        AsyncMock(return_value=store.PreviousFailure(job_id=previous_job_id)),
    )
    monkeypatch.setattr(store, "count_active_requests", AsyncMock(return_value=0))
    monkeypatch.setattr(store, "close_own_failed_requests", AsyncMock(return_value=1))
    monkeypatch.setattr(
        bulk_store, "repoint_active_items_from_failed_jobs", AsyncMock(return_value=0)
    )
    monkeypatch.setattr(store, "create_job_if_absent", AsyncMock(return_value=uuid.uuid4()))
    monkeypatch.setattr(store, "attach_requester", AsyncMock())


async def test_try_again_cierra_el_fallo_crea_job_nuevo_y_pasa_por_attach_requester() -> None:
    previous_job_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch = pytest.MonkeyPatch()
    try:
        _patch_pipeline_with_paused_failure(monkeypatch, previous_job_id)
        service = AcquisitionService(engine=object(), settings=AcquisitionSettings())  # type: ignore[arg-type]
        connection = object()

        result = await service.ensure_playable_on(
            connection,  # type: ignore[arg-type]
            track_id=_TRACK, variant_key=_VARIANT_KEY, user_id=user_id,
            origin=RequesterOrigin.PLAY_CONFIRM, on_failed=OnFailedPolicy.RETRY,
        )

        assert result.outcome is EnsureOutcome.ACCEPTED
        store.close_own_failed_requests.assert_awaited_once_with(  # type: ignore[attr-defined]
            connection, user_id=user_id, track_id=_TRACK, variant_key=_VARIANT_KEY
        )
        assert result.job_id != previous_job_id
        store.attach_requester.assert_awaited_once_with(  # type: ignore[attr-defined]
            connection, job_id=result.job_id, user_id=user_id,
            origin=RequesterOrigin.PLAY_CONFIRM,
        )
    finally:
        monkeypatch.undo()


async def test_con_politica_skip_la_solicitud_pausada_no_se_reactiva(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_pipeline_with_paused_failure(monkeypatch, uuid.uuid4())
    service = AcquisitionService(engine=object(), settings=AcquisitionSettings())  # type: ignore[arg-type]

    result = await service.ensure_playable_on(
        object(),  # type: ignore[arg-type]
        track_id=_TRACK, variant_key=_VARIANT_KEY, user_id=uuid.uuid4(),
        origin=RequesterOrigin.PLAY_CONFIRM, on_failed=OnFailedPolicy.SKIP,
    )

    assert result.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED
    store.attach_requester.assert_not_awaited()  # type: ignore[attr-defined]


def test_el_sql_de_attach_requester_reactiva_la_solicitud_pausada() -> None:
    sql = str(store._ATTACH_REQUESTER_SQL)
    assert "WHERE state IN ('active', 'paused')" in sql
    assert "DO UPDATE SET state = 'active'" in sql


def test_los_sql_de_fallo_previo_cuentan_las_solicitudes_pausadas() -> None:
    for statement in (store._FIND_PREVIOUS_FAILURE_SQL, store._FIND_OWN_PREVIOUS_FAILURES_SQL):
        assert "jr.state <> 'cancelled'" in str(statement)


# --- Prioridad 2 (D3-A-H.1): cancelar es idéntico en los dos casos --------------


class _FakeTransaction:
    def __init__(self, connection: object) -> None:
        self._connection = connection

    async def __aenter__(self) -> object:
        return self._connection

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


class _FakeEngine:
    def begin(self) -> _FakeTransaction:
        return _FakeTransaction(object())


class _RealWithdrawFakeService(_FakeAcquisitionService):
    """Delega `withdraw_request` en el servicio real, con el almacén sustituido."""

    async def withdraw_request(self, *, job_id: uuid.UUID, user_id: uuid.UUID) -> WithdrawOutcome:
        real = AcquisitionService(engine=_FakeEngine(), settings=AcquisitionSettings())  # type: ignore[arg-type]
        return await real.withdraw_request(job_id=job_id, user_id=user_id)


async def _cancel_paused_row(
    monkeypatch: pytest.MonkeyPatch, *, job_state: JobState, others_remain: bool, version: int
) -> tuple[int, dict[str, object]]:
    monkeypatch.setattr(store, "lock_active_request_quota", AsyncMock())
    monkeypatch.setattr(bulk_store, "cancel_live_items_for_job", AsyncMock())
    monkeypatch.setattr(
        store, "lock_job", AsyncMock(return_value=store.LockedJob(id=_JOB_ID, state=job_state))
    )
    monkeypatch.setattr(store, "mark_requester_cancelled", AsyncMock(return_value=True))
    monkeypatch.setattr(store, "has_live_requesters", AsyncMock(return_value=others_remain))
    monkeypatch.setattr(store, "cancel_unclaimed_job", AsyncMock())
    monkeypatch.setattr(store, "request_job_cancellation", AsyncMock())
    monkeypatch.setattr(store, "record_job_event", AsyncMock())
    service = _RealWithdrawFakeService(download_version=version)
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")
    return response.status_code, response.json()


async def test_cancelar_fila_pausada_responde_igual_job_en_cola_que_descargando_otro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_code, queued_body = await _cancel_paused_row(
        monkeypatch, job_state=JobState.QUEUED, others_remain=False, version=4
    )
    downloading_code, downloading_body = await _cancel_paused_row(
        monkeypatch, job_state=JobState.DOWNLOADING, others_remain=True, version=5
    )

    assert queued_code == downloading_code == 200
    assert queued_body.keys() == downloading_body.keys()
    for key in queued_body.keys() - {"version"}:
        assert queued_body[key] == downloading_body[key], key
    assert queued_body["result"] == "cancelled"


async def test_el_servicio_devuelve_el_mismo_resultado_en_los_dos_casos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store, "lock_active_request_quota", AsyncMock())
    monkeypatch.setattr(bulk_store, "cancel_live_items_for_job", AsyncMock())
    monkeypatch.setattr(store, "mark_requester_cancelled", AsyncMock(return_value=True))
    monkeypatch.setattr(store, "cancel_unclaimed_job", AsyncMock())
    monkeypatch.setattr(store, "request_job_cancellation", AsyncMock())
    monkeypatch.setattr(store, "record_job_event", AsyncMock())
    service = AcquisitionService(engine=_FakeEngine(), settings=AcquisitionSettings())  # type: ignore[arg-type]
    outcomes = []
    for job_state, others in ((JobState.QUEUED, False), (JobState.DOWNLOADING, True)):
        monkeypatch.setattr(
            store, "lock_job",
            AsyncMock(return_value=store.LockedJob(id=_JOB_ID, state=job_state)),
        )
        monkeypatch.setattr(store, "has_live_requesters", AsyncMock(return_value=others))
        outcomes.append(await service.withdraw_request(job_id=_JOB_ID, user_id=uuid.uuid4()))
    assert outcomes == [WithdrawOutcome.WITHDRAWN, WithdrawOutcome.WITHDRAWN]
