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
from sqlalchemy.exc import DBAPIError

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
from melora.catalog.availability import TrackAvailability
from melora.platform.errors import DatabaseUnavailableError
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    EnsuredAvailability,
    EnsureOutcome,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
)


class _Tx:
    def __init__(self, connection: Any) -> None:
        self._connection = connection

    async def __aenter__(self) -> Any:
        return self._connection

    async def __aexit__(self, *args: object) -> bool:
        return False


class _Engine:
    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def begin(self) -> _Tx:
        return _Tx(self._connection)


DAILY_CAP = 5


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
        # `execute` solo lo usa la previsualización (`SET TRANSACTION READ ONLY`);
        # `scalar` es el `SELECT now()` del tope.
        self.connection = SimpleNamespace(
            execute=AsyncMock(), scalar=AsyncMock(return_value=datetime.now(UTC))
        )
        self.service = BulkDownloadService(
            engine=_Engine(self.connection),
            acquisition=self.acquisition,
            catalog=SimpleNamespace(),
            search_result_daily_cap=DAILY_CAP,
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
            (module, "find_visible_catalog_tracks"): {},
            (module, "count_search_result_downloads"): 0,
            (module, "load_track_availability"): {},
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
    monkeypatch.setattr(
        module.playlist_store, "read_owned_track_ids", AsyncMock(return_value=None)
    )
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


# --- external_album (S3b) ----------------------------------------------------

EXTERNAL_REF = "ytmusic:MPREb_abc"


def _external(*video_ids: str) -> list[module.ExternalBulkTrack]:
    return [
        module.ExternalBulkTrack(video_id=v, display_snapshot={"title": f"titulo {v}"})
        for v in video_ids
    ]


async def _create_external(
    world: _World, tracks: list[module.ExternalBulkTrack], *, acknowledge: bool = False
) -> module.CreateBulkResult:
    return await world.service.create_bulk(
        user_id=world.user_id,
        session_id=None,
        source_kind=BulkSourceKind.EXTERNAL_ALBUM,
        source_ref=EXTERNAL_REF,
        external_tracks=tracks,
        acknowledge_deferral=acknowledge,
    )


def _assert_no_writes(world: _World) -> None:
    for name in ("insert_bulk", "insert_items", "mark_bulk_finished"):
        world.patched[name].assert_not_awaited()
    world.acquisition.ensure_playable_on.assert_not_awaited()


@pytest.mark.asyncio
async def test_externa_mapeada_se_admite_como_pista_y_la_no_mapeada_queda_diferida(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    mapped, pooled, job = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    world.patched["find_visible_catalog_tracks"].return_value = {"v1": mapped, "v3": pooled}
    _ensure_by_track(
        world,
        {
            mapped: _ensured(EnsureOutcome.ACCEPTED, mapped, job),
            pooled: _ensured(EnsureOutcome.ALREADY_IN_POOL, pooled, None),
        },
    )

    result = await _create_external(world, _external("v1", "v2", "v3"))

    assert result.outcome is CreateBulkOutcome.CREATED
    assert (result.counts.total, result.counts.available, result.counts.deferred) == (3, 1, 1)
    first, second = world.inserted_items()
    assert (first.position, first.track_id, first.state) == (0, mapped, BulkItemState.ACTIVE)
    assert first.external_video_id is None
    assert (second.position, second.track_id, second.variant_key) == (1, None, None)
    assert (second.state, second.deferred_reason) == (
        BulkItemState.DEFERRED,
        BulkDeferredReason.MATERIALIZATION,
    )
    assert second.external_video_id == "v2"
    assert second.display_snapshot == {"title": "titulo v2"}
    assert world.acquisition.ensure_playable_on.await_count == 2
    assert world.patched["insert_bulk"].await_args.kwargs["source_ref"] == EXTERNAL_REF
    assert world.patched["insert_bulk"].await_args.kwargs["item_count"] == 3


@pytest.mark.asyncio
async def test_d219_lanza_sin_escribir_nada_si_las_sin_mapear_no_caben_hoy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    world.patched["count_search_result_downloads"].return_value = 1  # quedan 4 de 5
    world.patched["find_active_bulk"].return_value = _bulk(world.user_id)  # terminado

    with pytest.raises(module.BulkDeferralNotAcknowledgedError) as raised:
        await _create_external(world, _external(*[f"v{n}" for n in range(7)]))

    assert (raised.value.fits_today, raised.value.later) == (4, 3)
    _assert_no_writes(world)


@pytest.mark.asyncio
async def test_d219_con_acknowledge_crea_el_lote_con_todas_diferidas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    world.patched["count_search_result_downloads"].return_value = 1

    result = await _create_external(
        world, _external(*[f"v{n}" for n in range(7)]), acknowledge=True
    )

    assert result.outcome is CreateBulkOutcome.CREATED
    assert result.counts.deferred == 7
    assert {i.deferred_reason for i in world.inserted_items()} == {
        BulkDeferredReason.MATERIALIZATION
    }
    world.acquisition.ensure_playable_on.assert_not_awaited()


@pytest.mark.asyncio
async def test_d219_no_cuenta_las_mapeadas_ni_se_dispara_si_caben(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    world.patched["count_search_result_downloads"].return_value = 1  # quedan 4
    mapped = {f"v{n}": uuid.uuid4() for n in range(3)}  # 3 mapeadas + 4 sin mapear
    world.patched["find_visible_catalog_tracks"].return_value = mapped
    _ensure_by_track(
        world, {t: _ensured(EnsureOutcome.ALREADY_IN_POOL, t, None) for t in mapped.values()}
    )

    result = await _create_external(world, _external(*[f"v{n}" for n in range(7)]))

    assert result.outcome is CreateBulkOutcome.CREATED
    assert result.counts.deferred == 4


@pytest.mark.asyncio
async def test_d219_no_aplica_si_te_unes_a_un_lote_en_curso(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    world.patched["count_search_result_downloads"].return_value = DAILY_CAP
    world.patched["find_active_bulk"].return_value = _bulk(world.user_id)
    world.patched["bulk_is_in_progress"].return_value = True

    result = await _create_external(world, _external("v1", "v2"))

    assert result.outcome is CreateBulkOutcome.JOINED


@pytest.mark.asyncio
async def test_externa_exige_la_foto_y_las_internas_la_rechazan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    with pytest.raises(ValueError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.EXTERNAL_ALBUM,
            source_ref=EXTERNAL_REF,
        )
    with pytest.raises(ValueError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.LIKED,
            source_ref="liked",
            external_tracks=[],
        )
    with pytest.raises(BulkListNotFoundError):
        await world.service.create_bulk(
            user_id=world.user_id,
            session_id=None,
            source_kind=BulkSourceKind.EXTERNAL_ALBUM,
            source_ref="MPREb_sin_prefijo",
            external_tracks=[],
        )


# --- preview (S3b) -----------------------------------------------------------


@pytest.mark.asyncio
async def test_preview_externa_no_escribe_y_reparte_hoy_y_despues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    ready, absent = uuid.uuid4(), uuid.uuid4()
    world.patched["find_visible_catalog_tracks"].return_value = {"v1": ready, "v2": absent}
    world.patched["load_track_availability"].return_value = {
        ready: TrackAvailability.AVAILABLE,
        absent: TrackAvailability.METADATA_ONLY,
    }
    world.patched["count_search_result_downloads"].return_value = 3  # quedan 2

    preview = await world.service.preview_bulk(
        user_id=world.user_id,
        source_kind=BulkSourceKind.EXTERNAL_ALBUM,
        source_ref=EXTERNAL_REF,
        external_tracks=_external("v1", "v2", "v3", "v4", "v5"),
    )

    assert preview == module.BulkPreview(
        would_join=False, total=5, missing=4, external_missing=3, fits_today=2, later=1
    )
    _assert_no_writes(world)
    world.patched["lock_active_request_quota"].assert_not_awaited()
    first_statement = world.connection.execute.await_args_list[0].args[0]
    assert "READ ONLY" in str(first_statement)


@pytest.mark.asyncio
async def test_preview_de_lista_interna_no_da_hoy_ni_despues_y_detecta_unirse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [track])
    world.patched["load_track_availability"].return_value = {
        track: TrackAvailability.UNAVAILABLE
    }
    world.patched["find_active_bulk"].return_value = _bulk(world.user_id)
    world.patched["bulk_is_in_progress"].return_value = True

    preview = await world.service.preview_bulk(
        user_id=world.user_id, source_kind=BulkSourceKind.LIKED, source_ref="liked"
    )

    assert preview == module.BulkPreview(
        would_join=True, total=1, missing=1, external_missing=0, fits_today=None, later=None
    )
    _assert_no_writes(world)
    world.patched["count_search_result_downloads"].assert_not_awaited()


# --- F4: orden de admision, tope, foto de playlist, item_count ---------------


@pytest.mark.asyncio
async def test_se_admite_en_el_orden_de_la_lista(monkeypatch: pytest.MonkeyPatch) -> None:
    low, mid, high = sorted(uuid.uuid4() for _ in range(3))
    visible = [high, low, mid]
    world = _World(monkeypatch, visible)
    _ensure_by_track(
        world, {t: _ensured(EnsureOutcome.ACCEPTED, t, uuid.uuid4()) for t in visible}
    )

    await world.create()

    admitted = [c.kwargs["track_id"] for c in world.acquisition.ensure_playable_on.await_args_list]
    assert admitted == visible
    assert [(i.track_id, i.position) for i in world.inserted_items()] == [
        (high, 0),
        (low, 1),
        (mid, 2),
    ]


class _Deadlock(DBAPIError):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("stmt", {}, SimpleNamespace(sqlstate=sqlstate))


def _failing_first(world: _World, failures: list[Exception]) -> list[float]:
    """Hace que `lock_active_request_quota` lance `failures` en orden y luego
    funcione; devuelve la lista donde se anotan las esperas del reintento.
    """
    pending = list(failures)

    async def lock(*_a: Any, **_k: Any) -> None:
        if pending:
            raise pending.pop(0)

    world.patched["lock_active_request_quota"].side_effect = lock
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    world.service._retry_sleep = sleep
    return slept


@pytest.mark.asyncio
async def test_un_interbloqueo_se_reintenta_y_crea_un_solo_lote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [track])
    _ensure_by_track(world, {track: _ensured(EnsureOutcome.ACCEPTED, track, uuid.uuid4())})
    slept = _failing_first(world, [_Deadlock("40P01")])

    result = await world.create()

    assert result.outcome is CreateBulkOutcome.CREATED
    assert world.patched["insert_bulk"].await_count == 1
    assert len(slept) == 1 and 0.05 <= slept[0] <= 0.2


@pytest.mark.asyncio
async def test_tres_interbloqueos_seguidos_son_database_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [uuid.uuid4()])
    slept = _failing_first(world, [_Deadlock("40P01") for _ in range(3)])

    with pytest.raises(DatabaseUnavailableError):
        await world.create()

    assert len(slept) == 2
    assert world.patched["lock_active_request_quota"].await_count == 3
    world.patched["insert_bulk"].assert_not_awaited()


@pytest.mark.asyncio
async def test_un_error_de_base_que_no_es_interbloqueo_no_se_reintenta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [uuid.uuid4()])
    slept = _failing_first(world, [_Deadlock("55P03")])

    with pytest.raises(DatabaseUnavailableError):
        await world.create()

    assert slept == []
    assert world.patched["lock_active_request_quota"].await_count == 1


@pytest.mark.asyncio
async def test_liked_por_encima_del_tope_toma_las_mas_recientes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "MAX_BULK_ITEMS", 2)
    tracks = [uuid.uuid4() for _ in range(5)]
    world = _World(monkeypatch, tracks)
    world.patched["list_liked_tracks"].side_effect = lambda _c, _u, *, cursor, limit: [
        SimpleNamespace(track_id=t) for t in tracks[:limit]
    ]
    _ensure_by_track(
        world, {t: _ensured(EnsureOutcome.ACCEPTED, t, uuid.uuid4()) for t in tracks}
    )

    result = await world.create()

    assert world.patched["list_liked_tracks"].await_args.kwargs["limit"] == 2
    assert result.counts.total == 2
    assert {i.track_id for i in world.inserted_items()} == set(tracks[:2])


@pytest.mark.asyncio
async def test_el_tope_se_aplica_tambien_a_una_playlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "MAX_BULK_ITEMS", 2)
    tracks = [uuid.uuid4() for _ in range(4)]
    world = _World(monkeypatch, [])
    monkeypatch.setattr(
        module.playlist_store, "read_owned_track_ids", AsyncMock(return_value=tracks)
    )
    _ensure_by_track(
        world, {t: _ensured(EnsureOutcome.ACCEPTED, t, uuid.uuid4()) for t in tracks}
    )

    result = await world.service.create_bulk(
        user_id=world.user_id,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(uuid.uuid4()),
    )

    assert result.counts.total == 2


class _TracingEngine:
    """Anota cada `begin` y cada salida de transaccion, para ver el orden."""

    def __init__(self, connection: Any, events: list[str]) -> None:
        self._connection = connection
        self._events = events

    def begin(self) -> Any:
        events, connection = self._events, self._connection

        class _Traced:
            async def __aenter__(self) -> Any:
                events.append("begin")
                return connection

            async def __aexit__(self, *args: object) -> bool:
                events.append("end")
                return False

        return _Traced()


@pytest.mark.asyncio
async def test_la_foto_de_la_playlist_se_lee_en_su_propia_transaccion_antes_del_lote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [])
    events: list[str] = []
    world.service._engine = _TracingEngine(world.connection, events)
    monkeypatch.setattr(
        module.playlist_store,
        "read_owned_track_ids",
        AsyncMock(side_effect=lambda *a, **k: events.append("read") or [track]),
    )
    world.patched["lock_active_request_quota"].side_effect = lambda *a, **k: events.append("lock")
    _ensure_by_track(world, {track: _ensured(EnsureOutcome.ACCEPTED, track, uuid.uuid4())})

    await world.service.create_bulk(
        user_id=world.user_id,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(uuid.uuid4()),
    )

    assert events[:5] == ["begin", "read", "end", "begin", "lock"]


@pytest.mark.asyncio
async def test_preview_de_playlist_no_usa_la_lectura_con_bloqueo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = uuid.uuid4()
    world = _World(monkeypatch, [])
    locking = AsyncMock(side_effect=AssertionError("get_playlist toma FOR SHARE"))
    monkeypatch.setattr(module.playlist_store, "get_playlist", locking)
    monkeypatch.setattr(
        module.playlist_store, "read_owned_track_ids", AsyncMock(return_value=[track])
    )
    world.patched["load_track_availability"].return_value = {
        track: TrackAvailability.UNAVAILABLE
    }

    preview = await world.service.preview_bulk(
        user_id=world.user_id,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(uuid.uuid4()),
    )

    assert (preview.total, preview.missing) == (1, 1)
    locking.assert_not_awaited()


@pytest.mark.asyncio
async def test_item_count_no_cuenta_las_pistas_borradas_antes_de_la_admision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pooled, gone, queued = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    world = _World(monkeypatch, [pooled, gone, queued])
    _ensure_by_track(
        world,
        {
            pooled: _ensured(EnsureOutcome.ALREADY_IN_POOL, pooled, None),
            gone: TrackNotFoundError("borrada"),
            queued: _ensured(EnsureOutcome.ACCEPTED, queued, uuid.uuid4()),
        },
    )

    result = await world.create()

    assert world.patched["insert_bulk"].await_args.kwargs["item_count"] == 2
    assert (result.counts.total, result.counts.available) == (2, 1)


# --- external_album con copia del catálogo (S4c) ------------------------------


def _copy_position(track_id: uuid.UUID, *, is_missing: bool = False) -> Any:
    return SimpleNamespace(track_id=track_id, video_id=None, is_missing_upstream=is_missing)


def _copy(*positions: Any, fetched_at: datetime | None = None) -> Any:
    return SimpleNamespace(
        album_id=uuid.uuid4(),
        fetched_at=fetched_at or datetime.now(UTC),
        positions=positions,
    )


@pytest.mark.asyncio
async def test_copia_sus_posiciones_en_orden_y_sin_las_marcadas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [])
    first, marked, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(
        module,
        "load_album_copy",
        AsyncMock(
            return_value=_copy(
                _copy_position(first), _copy_position(marked, is_missing=True), _copy_position(third)
            )
        ),
    )

    assert await world.service.album_copy_track_ids("MPREb_abc") == [first, third]


@pytest.mark.asyncio
@pytest.mark.parametrize("copy", [None, "sin_lista"])
async def test_sin_copia_o_convertida_sin_lista_no_hay_posiciones(
    monkeypatch: pytest.MonkeyPatch, copy: str | None
) -> None:
    world = _World(monkeypatch, [])
    loaded = (
        None
        if copy is None
        else SimpleNamespace(album_id=uuid.uuid4(), fetched_at=None, positions=())
    )
    monkeypatch.setattr(module, "load_album_copy", AsyncMock(return_value=loaded))

    assert await world.service.album_copy_track_ids("MPREb_abc") is None


@pytest.mark.asyncio
async def test_lote_con_copia_admite_pistas_del_catalogo_sin_mapear_por_video_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Una posición OMV (pista del catálogo sin grabación) entra como pista, no
    como `ExternalBulkTrack` diferida por materialización."""
    world = _World(monkeypatch, [])
    first, omv, job = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _ensure_by_track(
        world,
        {
            first: _ensured(EnsureOutcome.ACCEPTED, first, job),
            omv: _ensured(EnsureOutcome.ACCEPTED, omv, uuid.uuid4()),
        },
    )

    result = await world.service.create_bulk(
        user_id=world.user_id,
        session_id=None,
        source_kind=BulkSourceKind.EXTERNAL_ALBUM,
        source_ref=EXTERNAL_REF,
        copy_track_ids=[first, omv],
    )

    assert result.outcome is CreateBulkOutcome.CREATED
    first_item, omv_item = world.inserted_items()
    assert (first_item.position, first_item.track_id) == (0, first)
    assert (omv_item.position, omv_item.track_id) == (1, omv)
    assert first_item.external_video_id is None and omv_item.external_video_id is None
    assert first_item.state is BulkItemState.ACTIVE
    world.patched["find_visible_catalog_tracks"].assert_not_awaited()
    assert world.patched["insert_bulk"].await_args.kwargs["source_ref"] == EXTERNAL_REF
