"""Etapas gratuitas de loved (M22b S4a): referencia, orden de etapas y forma del SQL de R0."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm import loved_free_stages
from melora.lastfm.loved_free_stages import (
    _SELECT_RESOLVED_MEMORY,
    LovedFreeStages,
    loved_source_reference,
)
from melora.lastfm.loved_item_store import LovedItem
from melora.personalization.ytm_budget_store import ResolutionClass

R0_TRACK = uuid.uuid4()
R2_TRACK = uuid.uuid4()
MAP_TRACK = uuid.uuid4()
MAP_RESOLUTION = uuid.uuid4()


def make_item(artist_key: str = "artist", title_key: str = "title", version: int = 1) -> LovedItem:
    return LovedItem(
        user_id=uuid.uuid4(),
        artist_key=artist_key,
        title_key=title_key,
        artist_name="Artist",
        title="Title",
        loved_at=None,
        normalizer_version=version,
        resolution_class=ResolutionClass.LOVED_INCREMENTAL,
    )


class FakeResult:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class FakeConnection:
    def __init__(self, r0_row, executed):
        self._r0_row = r0_row
        self._executed = executed

    async def execute(self, statement, params):
        self._executed.append((statement, params))
        return FakeResult(self._r0_row)


class FakeEngine:
    def __init__(self, r0_row=None):
        self.executed: list = []
        self.connects = 0
        self._r0_row = r0_row

    def connect(self):
        self.connects += 1
        engine = self

        class Context:
            async def __aenter__(self):
                return FakeConnection(engine._r0_row, engine.executed)

            async def __aexit__(self, *exc):
                return False

        return Context()


class FakeMemory:
    def __init__(self, exact=None):
        self._exact = exact or {}
        self.calls: list = []

    async def exact_catalog_matches(self, keys):
        self.calls.append(keys)
        return self._exact


@pytest.fixture
def mapping_calls(monkeypatch):
    calls: list = []
    result = {"value": None}

    async def fake_find(connection, source_reference):
        calls.append(source_reference)
        return result["value"]

    monkeypatch.setattr(loved_free_stages, "find_resolved_mapping", fake_find)
    return SimpleNamespace(calls=calls, result=result)


def test_reference_format_encodes_separators_and_non_ascii() -> None:
    reference = loved_source_reference(make_item("ac:dc/x", "señor: niño", version=3))
    assert reference == "lastfm:loved:v3:ac%3Adc%2Fx:se%C3%B1or%3A%20ni%C3%B1o"


def test_reference_is_injective_over_colon_and_user_independent() -> None:
    first = loved_source_reference(make_item("a:b", "c"))
    second = loved_source_reference(make_item("a", "b:c"))
    assert first != second
    item = make_item()
    other_user = LovedItem(**{**item.__dict__, "user_id": uuid.uuid4()})
    assert loved_source_reference(item) == loved_source_reference(other_user)
    assert str(item.user_id) not in loved_source_reference(item)


async def test_r0_hit_short_circuits_r2_and_mapping(mapping_calls) -> None:
    engine = FakeEngine(r0_row=SimpleNamespace(track_id=R0_TRACK))
    memory = FakeMemory({("artist", "title"): R2_TRACK})
    hit = await LovedFreeStages(engine, memory).find(make_item())
    assert (hit.track_id, hit.via) == (R0_TRACK, "r0")
    assert memory.calls == []
    assert mapping_calls.calls == []


async def test_r2_hit_short_circuits_mapping(mapping_calls) -> None:
    memory = FakeMemory({("artist", "title"): R2_TRACK})
    hit = await LovedFreeStages(FakeEngine(), memory).find(make_item())
    assert (hit.track_id, hit.via) == (R2_TRACK, "r2")
    assert memory.calls == [[("artist", "title")]]
    assert mapping_calls.calls == []


async def test_mapping_hit_carries_resolution_id(mapping_calls) -> None:
    mapping_calls.result["value"] = (MAP_RESOLUTION, MAP_TRACK)
    item = make_item("a:b", "c")
    hit = await LovedFreeStages(FakeEngine(), FakeMemory()).find(item)
    assert (hit.track_id, hit.via, hit.mapped_resolution_id) == (MAP_TRACK, "mapping", MAP_RESOLUTION)
    assert mapping_calls.calls == [loved_source_reference(item)]


async def test_no_stage_hits_returns_none(mapping_calls) -> None:
    assert await LovedFreeStages(FakeEngine(), FakeMemory()).find(make_item()) is None


async def test_r0_query_is_parameterised_with_current_version(mapping_calls) -> None:
    engine = FakeEngine()
    await LovedFreeStages(engine, FakeMemory()).find(make_item("a", "t"))
    statement, params = engine.executed[0]
    assert statement is _SELECT_RESOLVED_MEMORY
    assert params == {"artist_key": "a", "title_key": "t", "version": NORMALIZER_VERSION}


def test_r0_sql_reads_no_expires_at_and_filters_resolved_current_live() -> None:
    sql = str(_SELECT_RESOLVED_MEMORY)
    assert "expires_at" not in sql
    assert "outcome = 'resolved'" in sql
    assert "normalizer_version = :version" in sql
    assert "track_id IS NOT NULL" in sql
    assert "COALESCE(t.merged_into_id, t.id)" in sql
    assert "IS NULL" not in sql.replace("track_id IS NOT NULL", "")
