"""`AcquisitionService.ensure_playable_on` (M14 S3a), sin base real.

El núcleo corre sobre una conexión que le pasa quien llama, que ya tiene la
clave advisory 5. Estas pruebas fijan lo que el lote necesita de él: que no
abre transacción, que no toma el lock y que la excepción de cuota sale tal cual
para que el lote la capture pista a pista.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.acquisition import service as service_module
from melora.acquisition import store
from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import (
    AcquisitionService,
    ActiveRequestQuotaExceededError,
    EnsureOutcome,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.availability import TrackAvailability

_VARIANT_KEY = "audio"


class _ExplodingEngine:
    """Cualquier uso del motor es un fallo: el núcleo no abre transacciones."""

    def begin(self) -> Any:
        raise AssertionError("ensure_playable_on no debe abrir una transacción")

    def connect(self) -> Any:
        raise AssertionError("ensure_playable_on no debe abrir una conexión")


def _patch_pipeline(
    monkeypatch: pytest.MonkeyPatch, *, track_id: uuid.UUID, active_requests: int
) -> AsyncMock:
    lock = AsyncMock()
    monkeypatch.setattr(store, "lock_active_request_quota", lock)
    monkeypatch.setattr(store, "track_variant_key", AsyncMock(return_value=_VARIANT_KEY))
    monkeypatch.setattr(service_module, "lock_live_track_id", AsyncMock(return_value=track_id))
    monkeypatch.setattr(
        service_module.matching_store,
        "confirmed_identity_of",
        AsyncMock(return_value=MagicMock()),
    )
    monkeypatch.setattr(
        service_module,
        "load_track_availability",
        AsyncMock(return_value={track_id: TrackAvailability.METADATA_ONLY}),
    )
    monkeypatch.setattr(store, "find_live_job", AsyncMock(return_value=None))
    monkeypatch.setattr(store, "find_live_requester_state", AsyncMock(return_value=None))
    monkeypatch.setattr(store, "find_previous_failure", AsyncMock(return_value=None))
    monkeypatch.setattr(
        store, "count_active_requests", AsyncMock(return_value=active_requests)
    )
    monkeypatch.setattr(
        store, "create_job_if_absent", AsyncMock(return_value=uuid.uuid4())
    )
    monkeypatch.setattr(store, "attach_requester", AsyncMock())
    monkeypatch.setattr(store, "close_own_failed_requests", AsyncMock(return_value=1))
    monkeypatch.setattr(
        service_module.bulk_store,
        "repoint_active_items_from_failed_jobs",
        AsyncMock(return_value=0),
    )
    return lock


def _service(max_active: int | None) -> AcquisitionService:
    return AcquisitionService(
        engine=_ExplodingEngine(),  # type: ignore[arg-type]
        settings=AcquisitionSettings(max_active_requests_per_user=max_active),
    )


async def test_core_neither_locks_nor_opens_a_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track_id = uuid.uuid4()
    lock = _patch_pipeline(monkeypatch, track_id=track_id, active_requests=0)

    result = await _service(None).ensure_playable_on(
        object(),  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=uuid.uuid4(),
        origin=RequesterOrigin.DOWNLOAD_ALL,
    )

    assert result.outcome is EnsureOutcome.ACCEPTED
    assert result.created is True
    lock.assert_not_awaited()


@pytest.mark.parametrize(
    ("origin", "writes"),
    [
        (RequesterOrigin.PLAY_CONFIRM, True),
        (RequesterOrigin.EXPLICIT_DOWNLOAD, True),
        (RequesterOrigin.DOWNLOAD_ALL, False),
    ],
)
async def test_active_requester_writes_only_for_loose_origins(
    monkeypatch: pytest.MonkeyPatch, origin: RequesterOrigin, writes: bool
) -> None:
    track_id = uuid.uuid4()
    user_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=99)
    live_job = MagicMock(id=uuid.uuid4())
    monkeypatch.setattr(store, "find_live_job", AsyncMock(return_value=live_job))
    monkeypatch.setattr(
        store,
        "find_live_requester_state",
        AsyncMock(return_value=service_module.RequesterState.ACTIVE),
    )
    connection = object()

    # Cuota al límite: si la suelta la consumiera, saltaría la excepción.
    result = await _service(1).ensure_playable_on(
        connection,  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=user_id,
        origin=origin,
    )

    assert result.outcome is EnsureOutcome.ACCEPTED
    assert result.created is False
    attach = store.attach_requester  # type: ignore[attr-defined]
    if writes:
        attach.assert_awaited_once_with(
            connection, job_id=live_job.id, user_id=user_id, origin=origin
        )
    else:
        attach.assert_not_awaited()
    store.count_active_requests.assert_not_awaited()  # type: ignore[attr-defined]


def _patch_paused_requester(monkeypatch: pytest.MonkeyPatch) -> Any:
    live_job = MagicMock(id=uuid.uuid4())
    monkeypatch.setattr(store, "find_live_job", AsyncMock(return_value=live_job))
    monkeypatch.setattr(
        store,
        "find_live_requester_state",
        AsyncMock(return_value=service_module.RequesterState.PAUSED),
    )
    return live_job


async def test_paused_requester_stays_paused_for_download_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-239: un lote no reanuda; ni escritura, ni cuota, ni on_failed."""
    track_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=99)
    live_job = _patch_paused_requester(monkeypatch)

    # Cuota al límite: si la consumiera, saltaría la excepción.
    result = await _service(1).ensure_playable_on(
        object(),  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=uuid.uuid4(),
        origin=RequesterOrigin.DOWNLOAD_ALL,
    )

    assert result.outcome is EnsureOutcome.ACCEPTED
    assert result.created is False
    assert result.job_id == live_job.id
    store.attach_requester.assert_not_awaited()  # type: ignore[attr-defined]
    store.count_active_requests.assert_not_awaited()  # type: ignore[attr-defined]
    store.find_previous_failure.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "origin", [RequesterOrigin.EXPLICIT_DOWNLOAD, RequesterOrigin.PLAY_CONFIRM]
)
async def test_paused_requester_resumes_for_loose_origins(
    monkeypatch: pytest.MonkeyPatch, origin: RequesterOrigin
) -> None:
    """D-239: pedir esa pista en concreto reanuda, pasando por la cuota."""
    track_id = uuid.uuid4()
    user_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=0)
    live_job = _patch_paused_requester(monkeypatch)
    connection = object()

    result = await _service(5).ensure_playable_on(
        connection,  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=user_id,
        origin=origin,
    )

    assert result.outcome is EnsureOutcome.ACCEPTED
    store.count_active_requests.assert_awaited()  # type: ignore[attr-defined]
    store.attach_requester.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection, job_id=live_job.id, user_id=user_id, origin=origin
    )


async def test_try_again_after_failure_never_reaches_the_paused_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-238: con el job `failed` no hay job vivo, y el reintento sigue."""
    track_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=0)
    monkeypatch.setattr(
        store,
        "find_previous_failure",
        AsyncMock(return_value=MagicMock(job_id=uuid.uuid4())),
    )

    result = await _service(5).ensure_playable_on(
        object(),  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=uuid.uuid4(),
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        on_failed=service_module.OnFailedPolicy.RETRY,
    )

    assert result.outcome is EnsureOutcome.ACCEPTED
    store.find_live_requester_state.assert_not_awaited()  # type: ignore[attr-defined]
    store.close_own_failed_requests.assert_awaited_once()  # type: ignore[attr-defined]


def _repoint() -> Any:
    return service_module.bulk_store.repoint_active_items_from_failed_jobs


async def _retry_with_failure(
    monkeypatch: pytest.MonkeyPatch,
    *,
    has_failure: bool,
    live_job: Any = None,
    created_id: uuid.UUID | None = None,
    concurrent_job: Any = None,
    on_failed: service_module.OnFailedPolicy = service_module.OnFailedPolicy.RETRY,
    order: Any = None,
) -> tuple[Any, Any, uuid.UUID, uuid.UUID]:
    track_id = uuid.uuid4()
    user_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=0)
    if has_failure:
        monkeypatch.setattr(
            store,
            "find_previous_failure",
            AsyncMock(return_value=MagicMock(job_id=uuid.uuid4())),
        )
    # El pipeline pide `find_live_job` dos veces cuando se pierde la carrera:
    # la primera antes de la política y la segunda al converger.
    monkeypatch.setattr(
        store, "find_live_job", AsyncMock(side_effect=[live_job, concurrent_job])
    )
    monkeypatch.setattr(store, "create_job_if_absent", AsyncMock(return_value=created_id))
    if order is not None:
        # Un padre común registra el orden relativo de las cuatro escrituras.
        order.attach_mock(store.close_own_failed_requests, "close")
        order.attach_mock(store.create_job_if_absent, "create")
        order.attach_mock(_repoint(), "repoint")
        order.attach_mock(store.attach_requester, "attach")
    connection = object()
    result = await _service(5).ensure_playable_on(
        connection,  # type: ignore[arg-type]
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        user_id=user_id,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        on_failed=on_failed,
    )
    return result, connection, track_id, user_id


def _write_order(order: Any) -> list[str]:
    return [name for name, _args, _kwargs in order.mock_calls]


async def test_retry_new_job_orders_close_create_repoint_attach(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = MagicMock()
    await _retry_with_failure(
        monkeypatch, has_failure=True, created_id=uuid.uuid4(), order=order
    )
    # El reapuntado va antes de `attach_requester`: éste recalcula el rango
    # efectivo del destino y debe ver ya los items reapuntados.
    assert _write_order(order) == ["close", "create", "repoint", "attach"]


async def test_retry_lost_race_orders_close_create_repoint_attach(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = MagicMock()
    winner = MagicMock(id=uuid.uuid4(), state=service_module.JobState.QUEUED)
    await _retry_with_failure(
        monkeypatch,
        has_failure=True,
        created_id=None,
        concurrent_job=winner,
        order=order,
    )
    assert _write_order(order) == ["close", "create", "repoint", "attach"]


async def test_retry_with_a_live_job_orders_close_repoint_attach(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = MagicMock()
    await _retry_with_failure(
        monkeypatch,
        has_failure=True,
        live_job=MagicMock(id=uuid.uuid4()),
        order=order,
    )
    assert _write_order(order) == ["close", "repoint", "attach"]


async def test_retry_closes_own_failed_requests_then_creates_a_new_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    new_id = uuid.uuid4()
    result, connection, track_id, user_id = await _retry_with_failure(
        monkeypatch, has_failure=True, created_id=new_id
    )

    store.close_own_failed_requests.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection, user_id=user_id, track_id=track_id, variant_key=_VARIANT_KEY
    )
    store.create_job_if_absent.assert_awaited_once()  # type: ignore[attr-defined]
    store.attach_requester.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection,
        job_id=new_id,
        user_id=user_id,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
    )
    assert result.job_id == new_id
    assert result.created is True
    _repoint().assert_awaited_once_with(
        connection,
        user_id=user_id,
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        target_job_id=new_id,
    )


async def test_retry_converges_when_it_loses_the_creation_race(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    winner = MagicMock(id=uuid.uuid4(), state=service_module.JobState.QUEUED)
    result, connection, track_id, user_id = await _retry_with_failure(
        monkeypatch, has_failure=True, created_id=None, concurrent_job=winner
    )

    store.close_own_failed_requests.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection, user_id=user_id, track_id=track_id, variant_key=_VARIANT_KEY
    )
    store.attach_requester.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection,
        job_id=winner.id,
        user_id=user_id,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
    )
    assert result.job_id == winner.id
    assert result.created is False
    _repoint().assert_awaited_once_with(
        connection,
        user_id=user_id,
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        target_job_id=winner.id,
    )


async def test_retry_with_a_live_job_closes_the_failure_and_attaches_to_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_job = MagicMock(id=uuid.uuid4())
    result, connection, track_id, user_id = await _retry_with_failure(
        monkeypatch, has_failure=True, live_job=live_job
    )

    store.close_own_failed_requests.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection, user_id=user_id, track_id=track_id, variant_key=_VARIANT_KEY
    )
    store.create_job_if_absent.assert_not_awaited()  # type: ignore[attr-defined]
    store.attach_requester.assert_awaited_once_with(  # type: ignore[attr-defined]
        connection,
        job_id=live_job.id,
        user_id=user_id,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
    )
    assert result.job_id == live_job.id
    assert result.created is False
    _repoint().assert_awaited_once_with(
        connection,
        user_id=user_id,
        track_id=track_id,
        variant_key=_VARIANT_KEY,
        target_job_id=live_job.id,
    )


@pytest.mark.parametrize("with_live_job", [False, True])
async def test_without_a_previous_failure_nothing_is_closed(
    monkeypatch: pytest.MonkeyPatch, with_live_job: bool
) -> None:
    await _retry_with_failure(
        monkeypatch,
        has_failure=False,
        live_job=MagicMock(id=uuid.uuid4()) if with_live_job else None,
        created_id=uuid.uuid4(),
    )

    store.close_own_failed_requests.assert_not_awaited()  # type: ignore[attr-defined]
    _repoint().assert_not_awaited()


async def test_skip_policy_closes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    result, *_ = await _retry_with_failure(
        monkeypatch,
        has_failure=True,
        on_failed=service_module.OnFailedPolicy.SKIP,
    )

    assert result.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED
    store.close_own_failed_requests.assert_not_awaited()  # type: ignore[attr-defined]
    _repoint().assert_not_awaited()
    store.create_job_if_absent.assert_not_awaited()  # type: ignore[attr-defined]


async def test_core_raises_quota_error_without_swallowing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track_id = uuid.uuid4()
    _patch_pipeline(monkeypatch, track_id=track_id, active_requests=3)

    with pytest.raises(ActiveRequestQuotaExceededError) as raised:
        await _service(3).ensure_playable_on(
            object(),  # type: ignore[arg-type]
            track_id=track_id,
            variant_key=_VARIANT_KEY,
            user_id=uuid.uuid4(),
            origin=RequesterOrigin.DOWNLOAD_ALL,
        )

    assert (raised.value.limit, raised.value.active) == (3, 3)
    store.create_job_if_absent.assert_not_awaited()  # type: ignore[attr-defined]
