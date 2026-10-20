"""`load_list_bulk_info` (M14 S7b): cuándo hay `active_bulk` y qué lote cuenta."""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition import bulk_store
from melora.acquisition.models import BulkItemState, BulkSourceKind, BulkState
from melora.interfaces.http import list_bulk
from tests.unit.test_bulk_state import _bulk, _item

_USER = uuid.uuid4()
_SOURCE = (BulkSourceKind.PLAYLIST, "ref")


def _install(monkeypatch, *, active, latest, items):  # type: ignore[no-untyped-def]
    calls: list[uuid.UUID] = []

    async def find_active(connection, *, user_id, source_kind, source_ref):  # type: ignore[no-untyped-def]
        calls.append(user_id)
        return active

    async def find_latest(connection, *, user_id, source_kind, source_ref):  # type: ignore[no-untyped-def]
        calls.append(user_id)
        return latest

    async def list_items(connection, *, user_id, bulk_id):  # type: ignore[no-untyped-def]
        calls.append(user_id)
        return items

    async def job_states(connection, *, job_ids):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(bulk_store, "find_active_bulk", find_active)
    monkeypatch.setattr(bulk_store, "find_latest_bulk", find_latest)
    monkeypatch.setattr(bulk_store, "list_bulk_items", list_items)
    monkeypatch.setattr(bulk_store, "read_job_states", job_states)
    return calls


async def test_lote_activo_con_algo_diferido_se_anuncia_en_curso(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    bulk = _bulk()
    calls = _install(monkeypatch, active=bulk, latest=None, items=[_item(BulkItemState.DEFERRED)])
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info.active_bulk == {"id": str(bulk.id), "state": "in_progress"}
    assert set(calls) == {_USER}


async def test_lote_activo_con_pick_pendiente_espera_elecciones(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    bulk = _bulk()
    _install(monkeypatch, active=bulk, latest=None, items=[_item(BulkItemState.NEEDS_PICK)])
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info.active_bulk == {"id": str(bulk.id), "state": "waiting_for_choices"}


async def test_lote_guardado_finished_no_se_anuncia_aunque_tenga_picks_pendientes(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # F6b (R1'b-M1): sustituye a la regla de F1. `cancel_bulk` y `create_bulk`
    # solo ven lotes guardados `active`; anunciar uno `finished` ofrecería algo
    # que no se puede cancelar. El drenador reabre el lote al admitir el pick.
    bulk = _bulk(BulkState.FINISHED)
    _install(monkeypatch, active=None, latest=bulk, items=[_item(BulkItemState.NEEDS_PICK)])
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info.active_bulk is None


async def test_lote_activo_que_ya_solo_tiene_fallos_no_se_anuncia(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _install(monkeypatch, active=_bulk(), latest=None, items=[_item(BulkItemState.FAILED)])
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info.active_bulk is None


async def test_lote_cancelado_no_se_anuncia_pero_sus_cancelados_cuentan(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    cancelled = _item(BulkItemState.CANCELLED)
    _install(
        monkeypatch,
        active=None,
        latest=_bulk(BulkState.CANCELLED),
        items=[cancelled, _item(BulkItemState.FULFILLED)],
    )
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info.active_bulk is None
    assert info.cancelled_track_ids == {cancelled.track_id}


async def test_sin_ningun_lote_no_hay_nada(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _install(monkeypatch, active=None, latest=None, items=[])
    info = await list_bulk.load_list_bulk_info(object(), user_id=_USER, source=_SOURCE)  # type: ignore[arg-type]
    assert info is list_bulk.NO_BULK
