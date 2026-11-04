"""Abrir el expediente de una loved (M22b S4c): parámetros del SQL, reutilización, carrera y recheck del ítem."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from melora.lastfm.loved_case_store import (
    _EXPIRE_OWN_CASE,
    _INSERT_LOVED_CASE,
    _LOCK_OWN_OPEN_CASE,
    _OWN_CLOSED_CASE_PICK,
    _OWN_OPEN_CASE,
    _POINT_ITEM_AT_CASE,
    LovedCaseStore,
)
import pytest

from melora.lastfm import loved_case_store
from melora.lastfm.loved_free_stages import FreeHit, loved_source_reference
from melora.lastfm.loved_item_store import LovedItem
from melora.personalization.ytm_budget_store import ResolutionClass


def make_item() -> LovedItem:
    return LovedItem(
        user_id=uuid.uuid4(),
        artist_key="ac/dc",
        title_key="back: in black",
        artist_name="AC/DC",
        title="Back In Black",
        loved_at=None,
        normalizer_version=1,
        resolution_class=ResolutionClass.LOVED_INCREMENTAL,
    )


class FakeResult:
    def __init__(self, row=None, rowcount=1):
        self._row = row
        self.rowcount = rowcount

    def first(self):
        return self._row


class FakeConnection:
    """Responde por sentencia: `selects` es una cola de filas para `_OWN_OPEN_CASE`."""

    def __init__(self, selects, inserted, update_rowcount, owned):
        self.selects = list(selects)
        self.inserted = inserted
        self.update_rowcount = update_rowcount
        self.owned = owned
        self.executed: list = []

    async def execute(self, statement, params):
        self.executed.append((statement, params))
        if statement is _LOCK_OWN_OPEN_CASE:
            return FakeResult(self.owned)
        if statement is _OWN_OPEN_CASE:
            return FakeResult(self.selects.pop(0))
        if statement is _INSERT_LOVED_CASE:
            return FakeResult(SimpleNamespace(id=params["id"]) if self.inserted else None)
        return FakeResult(rowcount=self.update_rowcount)


class FakeBegin:
    def __init__(self, engine):
        self._engine = engine

    async def __aenter__(self):
        return self._engine.connection

    async def __aexit__(self, exc_type, exc, tb):
        self._engine.committed = exc_type is None
        return False


class FakeEngine:
    def __init__(self, selects=(None,), inserted=True, update_rowcount=1, owned=None):
        self.connection = FakeConnection(selects, inserted, update_rowcount, owned)
        self.committed: bool | None = None

    def begin(self):
        return FakeBegin(self)

    def connect(self):
        return FakeBegin(self)

    def statements(self):
        return [statement for statement, _ in self.connection.executed]


def params_of(engine, statement):
    return next(params for stmt, params in engine.connection.executed if stmt is statement)


async def test_inserts_loved_sync_case_owned_by_the_item_user():
    item = make_item()
    engine = FakeEngine()

    opened = await LovedCaseStore(engine).open_case(item, duration_s=240)

    params = params_of(engine, _INSERT_LOVED_CASE)
    assert params["request_kind"] == "loved_sync"
    assert params["user_id"] == item.user_id
    assert params["source_reference"] == loved_source_reference(item)
    assert params["title"] == "Back In Black"
    assert json.loads(params["artists"]) == ["AC/DC"]
    assert params["duration_s"] == 240
    assert "track_id" in _INSERT_LOVED_CASE.text and "NULL)" in _INSERT_LOVED_CASE.text
    assert "ON CONFLICT DO NOTHING" in _INSERT_LOVED_CASE.text
    assert opened is not None and opened.created and opened.state == "queued"
    assert opened.case_id == params["id"]
    assert engine.committed is True


async def test_reuses_own_open_case_without_inserting():
    case_id = uuid.uuid4()
    engine = FakeEngine(selects=[SimpleNamespace(id=case_id, state="needs_choice")])

    opened = await LovedCaseStore(engine).open_case(make_item())

    assert _INSERT_LOVED_CASE not in engine.statements()
    assert opened is not None
    assert (opened.case_id, opened.state, opened.created) == (case_id, "needs_choice", False)
    update = params_of(engine, _POINT_ITEM_AT_CASE)
    assert update["resolution_id"] == case_id


async def test_race_rereads_the_case_the_other_writer_opened():
    case_id = uuid.uuid4()
    engine = FakeEngine(selects=[None, SimpleNamespace(id=case_id, state="queued")], inserted=False)

    opened = await LovedCaseStore(engine).open_case(make_item())

    assert engine.statements().count(_OWN_OPEN_CASE) == 2
    assert opened is not None
    assert (opened.case_id, opened.created) == (case_id, False)
    assert params_of(engine, _POINT_ITEM_AT_CASE)["resolution_id"] == case_id


async def test_item_update_filters_user_keys_and_pending_state():
    item = make_item()
    engine = FakeEngine()

    await LovedCaseStore(engine).open_case(item)

    params = params_of(engine, _POINT_ITEM_AT_CASE)
    assert params["user_id"] == item.user_id
    assert (params["artist_key"], params["title_key"]) == (item.artist_key, item.title_key)
    sql = _POINT_ITEM_AT_CASE.text
    assert "user_id = :user_id" in sql
    assert "resolution_state = 'pending_resolution'" in sql


async def test_item_no_longer_pending_rolls_back_and_returns_none():
    engine = FakeEngine(update_rowcount=0)

    opened = await LovedCaseStore(engine).open_case(make_item())

    assert opened is None
    assert engine.committed is False


async def test_find_open_case_returns_own_open_case_filtered_by_user_and_reference():
    case_id = uuid.uuid4()
    item = make_item()
    engine = FakeEngine(selects=[SimpleNamespace(id=case_id, state="needs_choice")])

    found = await LovedCaseStore(engine).find_open_case(item)

    assert found is not None
    assert (found.case_id, found.state, found.created) == (case_id, "needs_choice", False)
    params = params_of(engine, _OWN_OPEN_CASE)
    assert params == {"user_id": item.user_id, "source_reference": loved_source_reference(item)}
    assert engine.statements() == [_OWN_OPEN_CASE]


async def test_find_open_case_returns_none_when_there_is_none():
    assert await LovedCaseStore(FakeEngine(selects=[None])).find_open_case(make_item()) is None


class ClosedPickConnection(FakeConnection):
    """Devuelve `pick` sólo para `_OWN_CLOSED_CASE_PICK`."""

    def __init__(self, pick):
        super().__init__(selects=(), inserted=True, update_rowcount=1, owned=None)
        self.pick = pick

    async def execute(self, statement, params):
        self.executed.append((statement, params))
        return FakeResult(self.pick if statement is _OWN_CLOSED_CASE_PICK else None)


def closed_pick_engine(pick) -> FakeEngine:
    engine = FakeEngine()
    engine.connection = ClosedPickConnection(pick)
    return engine


async def test_closed_case_pick_returns_track_of_own_resolved_case():
    track_id = uuid.uuid4()
    case_id = uuid.uuid4()
    item = make_item()
    engine = closed_pick_engine(SimpleNamespace(track_id=track_id))

    picked = await LovedCaseStore(engine).closed_case_pick(item, case_id)

    assert picked == track_id
    assert engine.statements() == [_OWN_CLOSED_CASE_PICK]
    assert params_of(engine, _OWN_CLOSED_CASE_PICK) == {
        "id": case_id,
        "user_id": item.user_id,
        "resolved_manual": "resolved_manual",
        "resolved_auto": "resolved_auto",
    }


async def test_closed_case_pick_returns_none_when_no_row_matches():
    engine = closed_pick_engine(None)

    assert await LovedCaseStore(engine).closed_case_pick(make_item(), uuid.uuid4()) is None


def test_closed_case_pick_sql_filters_id_owner_both_states_and_track():
    sql = _OWN_CLOSED_CASE_PICK.text
    assert "id = :id" in sql
    assert "requested_by_user_id = :user_id" in sql
    assert "state IN (:resolved_manual, :resolved_auto)" in sql
    assert "track_id IS NOT NULL" in sql


def _mapping_hit() -> FreeHit:
    return FreeHit(track_id=uuid.uuid4(), via="mapping", mapped_resolution_id=uuid.uuid4())


def _patch_adopt(monkeypatch, returns: int) -> list[dict]:
    calls: list[dict] = []

    async def fake_adopt(connection, **kwargs):
        calls.append(kwargs)
        return returns

    monkeypatch.setattr(loved_case_store, "adopt_resolved_mapping", fake_adopt)
    return calls


async def test_expire_with_mapping_passes_own_case_and_mapped_case_and_commits(monkeypatch):
    calls = _patch_adopt(monkeypatch, 0)
    case_id, hit, engine = uuid.uuid4(), _mapping_hit(), FakeEngine(owned=SimpleNamespace(state="queued"))

    assert await LovedCaseStore(engine).expire_with_mapping(make_item(), case_id, hit) is True

    assert calls == [
        {"resolution_id": case_id, "mapped_resolution_id": hit.mapped_resolution_id, "track_id": hit.track_id}
    ]
    assert engine.committed is True


async def test_expire_with_mapping_checks_ownership_by_user_before_adopting(monkeypatch):
    calls = _patch_adopt(monkeypatch, 0)
    item, case_id = make_item(), uuid.uuid4()
    engine = FakeEngine(owned=SimpleNamespace(state="queued"))

    await LovedCaseStore(engine).expire_with_mapping(item, case_id, _mapping_hit())

    assert params_of(engine, _LOCK_OWN_OPEN_CASE) == {"id": case_id, "user_id": item.user_id}
    sql = _LOCK_OWN_OPEN_CASE.text
    assert "requested_by_user_id = :user_id" in sql and "FOR UPDATE" in sql and "track_id IS NULL" in sql
    assert len(calls) == 1


async def test_expire_with_mapping_of_foreign_or_closed_case_is_false_and_never_adopts(monkeypatch):
    calls = _patch_adopt(monkeypatch, 0)
    engine = FakeEngine(owned=None)

    assert await LovedCaseStore(engine).expire_with_mapping(make_item(), uuid.uuid4(), _mapping_hit()) is False
    assert calls == []
    assert engine.committed is False


async def test_expire_with_mapping_returns_false_and_rolls_back_when_case_was_not_open(monkeypatch):
    _patch_adopt(monkeypatch, -1)
    engine = FakeEngine(owned=SimpleNamespace(state="queued"))

    assert await LovedCaseStore(engine).expire_with_mapping(make_item(), uuid.uuid4(), _mapping_hit()) is False
    assert engine.committed is False


async def test_expire_with_mapping_expires_needs_choice_directly_without_adopting(monkeypatch):
    calls = _patch_adopt(monkeypatch, 0)
    item, case_id = make_item(), uuid.uuid4()
    engine = FakeEngine(owned=SimpleNamespace(state="needs_choice"), update_rowcount=1)

    assert await LovedCaseStore(engine).expire_with_mapping(item, case_id, _mapping_hit()) is True

    assert calls == []
    assert params_of(engine, _EXPIRE_OWN_CASE) == {"id": case_id, "user_id": item.user_id}
    assert engine.committed is True


async def test_expire_with_mapping_rejects_hits_that_are_not_from_a_mapping(monkeypatch):
    calls = _patch_adopt(monkeypatch, 0)
    store = LovedCaseStore(FakeEngine())

    with pytest.raises(ValueError):
        await store.expire_with_mapping(make_item(), uuid.uuid4(), FreeHit(track_id=uuid.uuid4(), via="r0"))
    with pytest.raises(ValueError):
        await store.expire_with_mapping(make_item(), uuid.uuid4(), FreeHit(track_id=uuid.uuid4(), via="mapping"))
    assert calls == []


async def test_expire_own_case_filters_by_user_and_open_state():
    item, case_id = make_item(), uuid.uuid4()
    engine = FakeEngine(update_rowcount=1)

    assert await LovedCaseStore(engine).expire_own_case(item, case_id) is True

    assert params_of(engine, _EXPIRE_OWN_CASE) == {"id": case_id, "user_id": item.user_id}
    sql = _EXPIRE_OWN_CASE.text
    assert "requested_by_user_id = :user_id" in sql
    assert "track_id IS NULL" in sql and "'queued'" in sql
    assert engine.committed is True


async def test_expire_own_case_is_false_when_nothing_matched():
    engine = FakeEngine(update_rowcount=0)

    assert await LovedCaseStore(engine).expire_own_case(make_item(), uuid.uuid4()) is False
