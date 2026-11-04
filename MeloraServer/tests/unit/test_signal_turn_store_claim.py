"""U de M22b S4f-3: el claim de turno cuenta los loved que esperan duración, con un motor de doble."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_duration_demand import LOVED_AWAITING_DURATION_SQL
from melora.lastfm.signal_turn_store import SignalTurnStore, _claim_turn_sql

_IDLE = "AND NOT (link.user_id = ANY(CAST(:idle_users AS uuid[])))"


def _sql(*, duration_demand: bool) -> str:
    return str(_claim_turn_sql(duration_demand=duration_demand))


def test_claim_with_demand_includes_loved_awaiting_duration() -> None:
    sql = _sql(duration_demand=True)
    assert "FROM lastfm_loved_item item WHERE item.user_id = link.user_id AND " + LOVED_AWAITING_DURATION_SQL in sql


def test_claim_idle_exclusion_wraps_both_branches() -> None:
    sql = _sql(duration_demand=True)
    mixes = sql.index("FROM mix_generation_state mix")
    loved = sql.index("FROM lastfm_loved_item item")
    idle = sql.index(_IDLE)
    assert sql.count("idle_users") == 1
    assert idle > loved > mixes
    # Los dos EXISTS cuelgan del mismo grupo que cierra con la exclusión: `((EXISTS ... OR EXISTS ...) AND NOT`.
    assert " OR ((EXISTS (SELECT 1 FROM mix_generation_state" in sql
    assert ")) " + _IDLE + ")" in sql
    assert "AND mix.demand <> 'none') OR EXISTS (SELECT 1 FROM lastfm_loved_item" in sql


def test_claim_without_demand_has_no_loved_nor_idle() -> None:
    sql = _sql(duration_demand=False)
    assert "lastfm_loved_item" not in sql
    assert "mix_generation_state" not in sql
    assert "idle_users" not in sql
    assert "normalizer_version" not in sql


class _Mappings:
    def first(self):
        return None


class _Result:
    def mappings(self):
        return _Mappings()


class _Connection:
    def __init__(self, executed: list[tuple[str, dict]]) -> None:
        self._executed = executed

    async def execute(self, statement, params=None):
        self._executed.append((str(statement), dict(params or {})))
        return _Result()


class _Engine:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict]] = []

    @asynccontextmanager
    async def begin(self):
        yield _Connection(self.executed)


def _claim_params(*, duration_demand: bool) -> dict:
    engine = _Engine()
    store = SignalTurnStore(engine, duration_demand=duration_demand)
    idle = uuid.UUID("44444444-4444-4444-4444-444444444444")
    asyncio.run(store.claim_turn(datetime(2026, 1, 1, tzinfo=UTC), idle_users=[idle]))
    claim = [params for sql, params in engine.executed if "LIMIT 1 FOR UPDATE" in sql]
    assert len(claim) == 1
    return claim[0]


def test_claim_params_carry_normalizer_version_only_with_demand() -> None:
    with_demand = _claim_params(duration_demand=True)
    assert with_demand["normalizer_version"] == NORMALIZER_VERSION
    assert len(with_demand["idle_users"]) == 1
    assert set(_claim_params(duration_demand=False)) == {"now"}
