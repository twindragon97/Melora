"""U de M22b S4f-2: fusión de demanda de duraciones y SQL de loved esperando duración, con un motor de doble."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_duration_demand import (
    LOVED_AWAITING_DURATION_SQL,
    LOVED_DURATION_BATCH,
    LovedDurationDemandStore,
    merge_duration_requests,
    wanted_durations_with_loved,
)
from melora.personalization.duration_demand import DurationRequest

_USER = uuid.UUID("33333333-3333-3333-3333-333333333333")


def _request(artist: str, title: str) -> DurationRequest:
    return DurationRequest(key=(artist, title), artist_name=artist.upper(), title=title.upper())


def test_merge_with_empty_loved_is_identical_to_mixes() -> None:
    mixes = (_request("a", "x"), _request("b", "y"))
    assert merge_duration_requests(mixes, ()) == mixes


def test_merge_orders_mixes_then_loved() -> None:
    mixes = (_request("a", "x"),)
    loved = (_request("b", "y"), _request("c", "z"))
    assert merge_duration_requests(mixes, loved) == (*mixes, *loved)


def test_merge_keeps_repeated_key_once_at_mixes_position() -> None:
    mixes = (_request("a", "x"), _request("b", "y"))
    loved = (DurationRequest(key=("a", "x"), artist_name="OTRO", title="OTRO"), _request("c", "z"))
    merged = merge_duration_requests(mixes, loved)
    assert [request.key for request in merged] == [("a", "x"), ("b", "y"), ("c", "z")]
    assert merged[0] is mixes[0]


class _Mixes:
    def __init__(self, requests: tuple[DurationRequest, ...]) -> None:
        self.requests = requests
        self.users: list[uuid.UUID] = []

    async def __call__(self, user_id: uuid.UUID):
        self.users.append(user_id)
        return self.requests


class _LovedStore:
    def __init__(self, requests: tuple[DurationRequest, ...]) -> None:
        self.requests = requests
        self.users: list[uuid.UUID] = []

    async def wanted(self, user_id: uuid.UUID):
        self.users.append(user_id)
        return self.requests


def test_composition_with_empty_loved_returns_mixes() -> None:
    mixes = _Mixes((_request("a", "x"), _request("b", "y")))
    result = asyncio.run(wanted_durations_with_loved(_USER, mixes=mixes, loved_store=_LovedStore(())))
    assert result == mixes.requests


def test_composition_puts_mixes_first_and_uses_same_user() -> None:
    mixes = _Mixes((_request("a", "x"),))
    loved = _LovedStore((_request("b", "y"),))
    result = asyncio.run(wanted_durations_with_loved(_USER, mixes=mixes, loved_store=loved))
    assert result == (*mixes.requests, *loved.requests)
    assert mixes.users == [_USER]
    assert loved.users == [_USER]


class _Result:
    def all(self):
        return [("artist", "title", "Artist", "Title")]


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
    async def connect(self):
        yield _Connection(self.executed)


def _wanted() -> tuple[tuple[DurationRequest, ...], list[tuple[str, dict]]]:
    engine = _Engine()
    result = asyncio.run(LovedDurationDemandStore(engine).wanted(_USER))  # type: ignore[arg-type]
    return result, engine.executed


def test_wanted_filters_by_user_and_awaiting_duration() -> None:
    _, executed = _wanted()
    assert len(executed) == 1
    sql, _ = executed[0]
    assert "item.user_id = :user_id" in sql
    assert "awaiting_duration_since IS NOT NULL" in sql
    assert "item.normalizer_version = :normalizer_version" in sql
    assert "NOT EXISTS (SELECT 1 FROM lastfm_track_duration duration" in sql
    assert "duration.expires_at > now()" in sql
    assert LOVED_AWAITING_DURATION_SQL in sql


def test_wanted_params_carry_user_version_and_limit() -> None:
    _, executed = _wanted()
    assert executed[0][1] == {"user_id": _USER, "normalizer_version": NORMALIZER_VERSION, "limit": 50}
    assert LOVED_DURATION_BATCH == 50


def test_wanted_converts_rows_to_duration_requests() -> None:
    result, _ = _wanted()
    assert result == (DurationRequest(key=("artist", "title"), artist_name="Artist", title="Title"),)
