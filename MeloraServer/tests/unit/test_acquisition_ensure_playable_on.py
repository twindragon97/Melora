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
    monkeypatch.setattr(store, "resolve_live_track_id", AsyncMock(return_value=track_id))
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
