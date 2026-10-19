"""`BulkDownloadService` (M14 S3), sin base real.

De orquestación: `bulk_store`, `store`, `like_store`, `playlist_store` y
`matching_store` se sustituyen por dobles; el núcleo `ensure_playable_on` es un
fake que contesta por `track_id`. Si el SQL hace lo que dice se prueba en
integración (S3-IT).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import bulk_service as module
from melora.acquisition import bulk_store, store
from melora.acquisition.bulk_service import (
    BulkDownloadService,
    BulkListNotFoundError,
    BulkNotFoundError,
    CreateBulkOutcome,
    UnsupportedBulkSourceError,
)
from melora.acquisition.bulk_store import BulkSnapshot
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
    JobState,
    RequesterOrigin,
)
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    EnsuredAvailability,
    EnsureOutcome,
    TrackIdentityNotConfirmedError,
)


class _Tx:
    async def __aenter__(self) -> Any:
        return "connection"

    async def __aexit__(self, *args: object) -> bool:
        return False


class _Engine:
    def begin(self) -> _Tx:
        return _Tx()


def _ensured(
    outcome: EnsureOutcome, track_id: uuid.UUID, job_id: uuid.UUID | None
) -> EnsuredAvailability:
    return EnsuredAvailability(
        outcome=outcome,
        track_id=track_id,
        job_id=job_id,
        job_state=None if job_id is None else JobState.QUEUED,
        created=False,
    )


def _bulk(
    user_id: uuid.UUID, *, state: BulkState = BulkState.ACTIVE, item_count: int = 2
) -> BulkSnapshot:
    return BulkSnapshot(
        id=uuid.uuid4(),
        user_id=user_id,
        source_kind=BulkSourceKind.LIKED,
        source_ref="liked",
        created_session_id=None,
        state=state,
        created_at=datetime.now(UTC),
        finished_at=None,
        cancelled_at=None,
        item_count=item_count,
    )


class _World:
    """Todo lo que el servicio toca, con valores por defecto de «nada que hacer»."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tracks: list[uuid.UUID]) -> None:
        self.user_id = uuid.uuid4()
        self.acquisition = SimpleNamespace(ensure_playable_on=AsyncMock())
        self.service = BulkDownloadService(
            engine=_Engine(), acquisition=self.acquisition, catalog=SimpleNamespace()
        )
        liked = [SimpleNamespace(track_id=t) for t in tracks]
        self.created_bulk = _bulk(self.user_id)
        defaults = {
            (store, "lock_active_request_quota"): None,
            (store, "track_variant_key"): "audio",
            (store, "lock_job"): store.LockedJob(id=uuid.uuid4(), state=JobState.QUEUED),
            (store, "mark_requester_cancelled"): True,
            (module.like_store, "count_liked_tracks"): len(tracks),
            (module.like_store, "list_liked_tracks"): liked,
            (module.matching_store, "find_pending_for_track"): None,
            (bulk_store, "find_active_bulk"): None,
            (bulk_store, "bulk_is_in_progress"): False,
            (bulk_store, "mark_bulk_finished"): True,
            (bulk_store, "list_bulk_items"): [],
            (bulk_store, "insert_bulk"): self.created_bulk.id,
            (bulk_store, "insert_items"): None,
            (bulk_store, "read_bulk"): self.created_bulk,
            (bulk_store, "cancel_bulk_items"): [],
            (bulk_store, "mark_bulk_cancelled"): True,
            (bulk_store, "user_has_other_live_item_on_job"): False,
            (module, "close_job_if_no_requesters"): None,
        }
        self.patched: dict[str, AsyncMock] = {}
        for (owner, name), value in defaults.items():
            mock = AsyncMock(return_value=value)
            monkeypatch.setattr(owner, name, mock)
            self.patched[name] = mock

    async def create(self) -> module.CreateBulkResult:
        return await self.service.create_bulk(
            user_id=self.user_id,
            session_id=None,
            source_kind=BulkSourceKind.LIKED,
            source_ref="liked",
        )

    def inserted_items(self) -> list[Any]:
        return list(self.patched["insert_items"].await_args.kwargs["items"])


def _ensure_by_track(world: _World, answers: dict[uuid.UUID, Any]) -> None:
    async def ensure(connection: Any, *, track_id: uuid.UUID, **kwargs: Any) -> Any:
        answer = answers[track_id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    world.acquisition.ensure_playable_on = AsyncMock(side_effect=ensure)


# --- create ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_crea_el_lote_con_un_item_por_pista_no_disponible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    available, queued, failed = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    world = _World(monkeypatch, [available, queued, failed])
    job, old_job = uuid.uuid4(), uuid.uuid4()
    _ensure_by_track(
        world,
        {
            available: _ensured(EnsureOutcome.ALREADY_IN_POOL, available, None),
            queued: _ensured(EnsureOutcome.ACCEPTED, queued, job),
            failed: _ensured(EnsureOutcome.PREVIOUS_FAILURE_SKIPPED, failed, old_job),
        },
    )

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.CREATED
    assert result.bulk == world.created_bulk
    assert (result.counts.total, result.counts.available) == (3, 1)
    assert (result.counts.active, result.counts.failed) == (1, 1)
    assert world.patched["insert_bulk"].await_args.kwargs["item_count"] == 3
    items = world.inserted_items()
    assert [(i.position, i.track_id, i.state) for i in items] == [
        (1, queued, BulkItemState.ACTIVE),
        (2, failed, BulkItemState.FAILED),
    ]
    assert items[0].job_id == job
    assert items[1].failure_class is BulkFailureClass.PREVIOUS_FAILURE
    kwargs = world.acquisition.ensure_playable_on.await_args.kwargs
    assert kwargs["origin"] is RequesterOrigin.DOWNLOAD_ALL


@pytest.mark.asyncio
async def test_la_clave_5_es_lo_primero_que_se_pide(monkeypatch: pytest.MonkeyPatch) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [track])
    _ensure_by_track(world, {track: _ensured(EnsureOutcome.ACCEPTED, track, uuid.uuid4())})
    order: list[str] = []
    world.patched["lock_active_request_quota"].side_effect = lambda *a, **k: order.append("lock")
    world.patched["count_liked_tracks"].side_effect = lambda *a, **k: order.append("read") or 1

    await world.create()

    assert order[0] == "lock"


@pytest.mark.asyncio
async def test_se_une_al_lote_en_curso_sin_tocar_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, [uuid.uuid4()])
    existing = _bulk(world.user_id)
    world.patched["find_active_bulk"].return_value = existing
    world.patched["bulk_is_in_progress"].return_value = True

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.JOINED
    assert result.bulk == existing
    world.acquisition.ensure_playable_on.assert_not_awaited()
    world.patched["mark_bulk_finished"].assert_not_awaited()
    world.patched["insert_bulk"].assert_not_awaited()


@pytest.mark.asyncio
async def test_asienta_el_lote_terminado_y_crea_otro(monkeypatch: pytest.MonkeyPatch) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [track])
    stale = _bulk(world.user_id)
    world.patched["find_active_bulk"].return_value = stale
    world.patched["bulk_is_in_progress"].return_value = False
    _ensure_by_track(world, {track: _ensured(EnsureOutcome.ACCEPTED, track, uuid.uuid4())})

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.CREATED
    world.patched["mark_bulk_finished"].assert_awaited_once()
    assert world.patched["mark_bulk_finished"].await_args.kwargs["bulk_id"] == stale.id


@pytest.mark.asyncio
async def test_nothing_missing_si_todo_esta_disponible_o_fallido_y_no_crea_lote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    available, failed = uuid.uuid4(), uuid.uuid4()
    world = _World(monkeypatch, [available, failed])
    _ensure_by_track(
        world,
        {
            available: _ensured(EnsureOutcome.ALREADY_IN_POOL, available, None),
            failed: _ensured(EnsureOutcome.PREVIOUS_FAILURE_SKIPPED, failed, uuid.uuid4()),
        },
    )

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.NOTHING_MISSING
    assert result.bulk is None
    assert (result.counts.total, result.counts.available, result.counts.failed) == (2, 1, 1)
    world.patched["insert_bulk"].assert_not_awaited()
    world.patched["insert_items"].assert_not_awaited()


@pytest.mark.asyncio
async def test_cuota_excedida_difiere_esa_pista_y_sigue_con_las_demas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    over, fine = uuid.uuid4(), uuid.uuid4()
    world = _World(monkeypatch, [over, fine])
    _ensure_by_track(
        world,
        {
            over: ActiveRequestQuotaExceededError(limit=1, active=1),
            fine: _ensured(EnsureOutcome.ACCEPTED, fine, uuid.uuid4()),
        },
    )

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.CREATED
    items = world.inserted_items()
    assert (items[0].state, items[0].deferred_reason) == (
        BulkItemState.DEFERRED,
        BulkDeferredReason.QUOTA,
    )
    assert items[1].state is BulkItemState.ACTIVE


@pytest.mark.asyncio
async def test_sin_identidad_con_pick_propio_es_needs_pick_y_sin_pick_es_deferred_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with_pick, without_pick = uuid.uuid4(), uuid.uuid4()
    world = _World(monkeypatch, [with_pick, without_pick])
    resolution = uuid.uuid4()
    _ensure_by_track(
        world,
        {
            with_pick: TrackIdentityNotConfirmedError("x"),
            without_pick: TrackIdentityNotConfirmedError("y"),
        },
    )

    async def pending(_connection: Any, *, track_id: uuid.UUID, **_kwargs: Any) -> Any:
        return resolution if track_id == with_pick else None

    world.patched["find_pending_for_track"].side_effect = pending

    await world.create()

    first, second = world.inserted_items()
    assert (first.state, first.resolution_id) == (BulkItemState.NEEDS_PICK, resolution)
    assert (second.state, second.deferred_reason) == (
        BulkItemState.DEFERRED,
        BulkDeferredReason.IDENTITY,
    )
    pending_kwargs = world.patched["find_pending_for_track"].await_args.kwargs
    assert pending_kwargs["requested_by_user_id"] == world.user_id


@pytest.mark.asyncio
async def test_una_pista_repetida_en_la_lista_se_pide_una_vez(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [track, track])
    _ensure_by_track(world, {track: _ensured(EnsureOutcome.ACCEPTED, track, uuid.uuid4())})

    result = await world.create()

    assert world.acquisition.ensure_playable_on.await_count == 1
    assert result.counts.total == 1


@pytest.mark.asyncio
async def test_tipos_no_admitidos_y_referencias_invalidas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    with pytest.raises(UnsupportedBulkSourceError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.ARTIST,
            source_ref="x",
        )
    with pytest.raises(BulkListNotFoundError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.PLAYLIST,
            source_ref="no-es-uuid",
        )


@pytest.mark.asyncio
async def test_playlist_ajena_o_inexistente_es_404(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, [])
    monkeypatch.setattr(module.playlist_store, "get_playlist", AsyncMock(return_value=None))
    with pytest.raises(BulkListNotFoundError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.PLAYLIST,
            source_ref=str(uuid.uuid4()),
        )


# --- cancel ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancelar_retira_solo_solicitudes_download_all_de_jobs_sin_otro_item_vivo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    mine, shared = uuid.uuid4(), uuid.uuid4()
    active = _bulk(world.user_id)
    world.patched["read_bulk"].return_value = active
    world.patched["cancel_bulk_items"].return_value = [shared, mine, mine]

    async def has_other(_connection: Any, *, job_id: uuid.UUID, **_kwargs: Any) -> bool:
        return job_id == shared

    world.patched["user_has_other_live_item_on_job"].side_effect = has_other

    await world.service.cancel_bulk(user_id=world.user_id, bulk_id=active.id)

    world.patched["mark_requester_cancelled"].assert_awaited_once()
    kwargs = world.patched["mark_requester_cancelled"].await_args.kwargs
    assert kwargs["job_id"] == mine
    assert kwargs["only_origin"] is RequesterOrigin.DOWNLOAD_ALL
    world.patched["close_job_if_no_requesters"].assert_awaited_once()
    world.patched["mark_bulk_cancelled"].assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelar_no_cierra_el_job_si_la_solicitud_no_era_del_lote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    active = _bulk(world.user_id)
    world.patched["read_bulk"].return_value = active
    world.patched["cancel_bulk_items"].return_value = [uuid.uuid4()]
    world.patched["mark_requester_cancelled"].return_value = False

    await world.service.cancel_bulk(user_id=world.user_id, bulk_id=active.id)

    world.patched["close_job_if_no_requesters"].assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [BulkState.FINISHED, BulkState.CANCELLED])
async def test_cancelar_un_lote_ya_cerrado_lo_devuelve_sin_tocar_nada(
    monkeypatch: pytest.MonkeyPatch, state: BulkState
) -> None:
    world = _World(monkeypatch, [])
    closed = _bulk(world.user_id, state=state)
    world.patched["read_bulk"].return_value = closed

    result = await world.service.cancel_bulk(user_id=world.user_id, bulk_id=closed.id)

    assert result == closed
    world.patched["cancel_bulk_items"].assert_not_awaited()
    world.patched["mark_bulk_cancelled"].assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelar_un_lote_ajeno_o_inexistente_es_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    world.patched["read_bulk"].return_value = None

    with pytest.raises(BulkNotFoundError):
        await world.service.cancel_bulk(user_id=world.user_id, bulk_id=uuid.uuid4())

    world.patched["cancel_bulk_items"].assert_not_awaited()
