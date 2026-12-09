"""Orquestador del refresco de una copia de álbum, sin base de datos.

Motor, proveedor y carátulas son dobles; `plan_album_refresh` y `apply_refresh` ya
tienen sus pruebas. Aquí importa el orden, quién llama a qué y con qué, y que el
refresco no gaste el cupo por usuario. La reserva real contra PostgreSQL es de las pruebas de integración.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from melora.catalog.album_refresh_apply import ApplyResult, ApplyStatus
from melora.catalog.album_refresh_plan import BACKOFF_WAIT, RefreshDecision, RefreshOutcome
from melora.interfaces.http import album_refresh as module
from melora.interfaces.http.album_refresh import (
    AlbumRefreshBudget,
    AlbumRefresher,
    RefreshRunStatus,
    needs_refresh,
)
from melora.interfaces.http.external_search import ExternalSearchService, ExternalStatus
from melora.providers.catalog import AlbumDetail, ImageRef
from melora.providers.errors import UpstreamUnavailable

_BROWSE_ID = "MPREb_abc123DEF45"
_NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
_MINE = _NOW + timedelta(minutes=5)
_IMAGES = (ImageRef("https://lh3.googleusercontent.com/x", 544, 544),)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Result:
    def __init__(self, row: object) -> None:
        self._row = row

    def one_or_none(self) -> object:
        return self._row


class _Connection:
    def __init__(self, engine: _Engine) -> None:
        self._engine = engine

    async def execute(self, statement: object, params: dict[str, Any]) -> _Result:
        if statement is module._CLAIM_SQL:
            self._engine.events.append("claim")
            return _Result(self._engine.claim_row)
        assert statement is module._RELEASE_SQL
        self._engine.events.append("release")
        self._engine.release_params = params
        return _Result(None)


class _Begin:
    def __init__(self, engine: _Engine) -> None:
        self._engine = engine

    async def __aenter__(self) -> _Connection:
        self._engine.events.append("begin")
        return _Connection(self._engine)

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _Engine:
    def __init__(self, claim_row: object) -> None:
        self.claim_row = claim_row
        self.events: list[str] = []
        self.release_params: dict[str, Any] | None = None

    def begin(self) -> _Begin:
        return _Begin(self)


class _Provider:
    def __init__(self, album: AlbumDetail | None | Exception) -> None:
        self._album = album
        self.calls = 0

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        self.calls += 1
        if isinstance(self._album, Exception):
            raise self._album
        return self._album


class _Limiter:
    def __init__(self) -> None:
        self.hits: list[str] = []

    def hit(self, key: str) -> tuple[bool, int]:
        self.hits.append(key)
        return True, 0


class _Artwork:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, str]] = []

    async def register_source(self, images: Any, kind: str) -> uuid.UUID:
        self.calls.append((images, kind))
        return _ARTWORK_ID


_ARTWORK_ID = uuid.uuid4()


def _album() -> AlbumDetail:
    return AlbumDetail(browse_id=_BROWSE_ID, title="Disco", images=_IMAGES)


class _Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, claimed: bool = True, album: Any = None) -> None:
        row = SimpleNamespace(refresh_claimed_until=_MINE, db_now=_NOW) if claimed else None
        self.engine = _Engine(row)
        self.provider = _Provider(_album() if album is None else album)
        self.limiter = _Limiter()
        self.artwork = _Artwork()
        self.clock = _Clock()
        self.budget = AlbumRefreshBudget(2, self.clock)
        self.search = ExternalSearchService(self.provider, limiter=self.limiter)  # type: ignore[arg-type]
        self.refresher = AlbumRefresher(self.engine, self.search, self.artwork, self.budget)  # type: ignore[arg-type]
        self.decision = RefreshDecision(
            RefreshOutcome.APPLY, wait=None, metadata=SimpleNamespace(title="Disco")  # type: ignore[arg-type]
        )
        self.plan_args: dict[str, Any] = {}
        self.apply_args: dict[str, Any] = {}
        self.apply_status = ApplyStatus.APPLIED
        self.apply_error: Exception | None = None

        async def load(connection: object, browse_id: str) -> object:
            return SimpleNamespace(upstream_suspect_since=None, positions=())

        def plan(**kwargs: Any) -> RefreshDecision:
            self.plan_args = kwargs
            return self.decision

        async def apply(connection: object, **kwargs: Any) -> ApplyResult:
            self.engine.events.append("apply")
            self.apply_args = kwargs
            if self.apply_error is not None:
                raise self.apply_error
            return ApplyResult(self.apply_status)

        monkeypatch.setattr(module, "load_refresh_input", load)
        monkeypatch.setattr(module, "plan_album_refresh", plan)
        monkeypatch.setattr(module, "apply_refresh", apply)


# --- presupuesto -------------------------------------------------------------


def test_budget_allows_n_then_denies() -> None:
    budget = AlbumRefreshBudget(3, _Clock())
    assert [budget.try_acquire() for _ in range(4)] == [True, True, True, False]


def test_budget_window_is_rolling() -> None:
    clock = _Clock()
    budget = AlbumRefreshBudget(2, clock)
    assert budget.try_acquire()
    clock.now += 1800
    assert budget.try_acquire()
    assert not budget.try_acquire()
    clock.now += 1800  # el primero cumple la hora, el segundo no
    assert budget.try_acquire()
    assert not budget.try_acquire()
    clock.now += 1800
    assert budget.try_acquire()


@pytest.mark.asyncio
async def test_budget_counts_failed_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch, album=UpstreamUnavailable("caído"))
    first = await rig.refresher.refresh(_BROWSE_ID)
    second = await rig.refresher.refresh(_BROWSE_ID)
    third = await rig.refresher.refresh(_BROWSE_ID)
    assert rig.plan_args["status"].value == "unavailable"
    assert [first.status, second.status] == [RefreshRunStatus.APPLIED] * 2
    assert third.status is RefreshRunStatus.BUDGET_EXHAUSTED
    assert rig.provider.calls == 2


# --- cupo por usuario ----------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_album_for_refresh_does_not_touch_user_limiter() -> None:
    limiter = _Limiter()
    service = ExternalSearchService(_Provider(_album()), limiter=limiter)  # type: ignore[arg-type]
    fetched = await service.fetch_album_for_refresh(browse_id=_BROWSE_ID)
    assert fetched.status is ExternalStatus.OK
    assert limiter.hits == []


@pytest.mark.asyncio
async def test_fetch_album_still_uses_user_limiter() -> None:
    limiter = _Limiter()
    user = uuid.uuid4()
    service = ExternalSearchService(_Provider(_album()), limiter=limiter)  # type: ignore[arg-type]
    await service.fetch_album(user_id=user, browse_id=_BROWSE_ID)
    assert limiter.hits == [str(user)]


@pytest.mark.asyncio
async def test_refresh_never_uses_user_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch)
    await rig.refresher.refresh(_BROWSE_ID)
    assert rig.limiter.hits == []
    assert rig.provider.calls == 1


# --- refresco ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_claim_lost_makes_no_provider_call(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch, claimed=False)
    result = await rig.refresher.refresh(_BROWSE_ID)
    assert result.status is RefreshRunStatus.NOT_CLAIMED
    assert rig.provider.calls == 0
    assert "apply" not in rig.engine.events


@pytest.mark.asyncio
async def test_budget_exhausted_releases_claim_without_provider_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(monkeypatch)
    rig.budget = AlbumRefreshBudget(0, rig.clock)
    rig.refresher = AlbumRefresher(rig.engine, rig.search, rig.artwork, rig.budget)  # type: ignore[arg-type]
    result = await rig.refresher.refresh(_BROWSE_ID)
    assert result.status is RefreshRunStatus.BUDGET_EXHAUSTED
    assert rig.provider.calls == 0
    assert rig.engine.release_params is not None
    assert rig.engine.release_params["mine"] == _MINE
    assert "apply" not in rig.engine.events


@pytest.mark.asyncio
async def test_happy_path_applies_decision_with_mine_and_db_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(monkeypatch)
    result = await rig.refresher.refresh(_BROWSE_ID)
    assert result.status is RefreshRunStatus.APPLIED
    assert result.outcome is RefreshOutcome.APPLY
    assert rig.apply_args == {
        "browse_id": _BROWSE_ID,
        "mine": _MINE,
        "decision": rig.decision,
        "artwork_id": _ARTWORK_ID,
        "now": _NOW,
    }
    assert rig.plan_args["now"] == _NOW
    assert rig.plan_args["album"] is not None


@pytest.mark.asyncio
async def test_register_source_called_with_provider_images_when_metadata_applies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(monkeypatch)
    rig.decision = RefreshDecision(
        RefreshOutcome.METADATA_ONLY, wait=BACKOFF_WAIT, metadata=SimpleNamespace()  # type: ignore[arg-type]
    )
    await rig.refresher.refresh(_BROWSE_ID)
    assert rig.artwork.calls == [(_IMAGES, "cover")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "decision",
    [
        RefreshDecision(RefreshOutcome.BACKOFF, wait=BACKOFF_WAIT),
        RefreshDecision(RefreshOutcome.SKIP_CAP, wait=BACKOFF_WAIT),
        RefreshDecision(RefreshOutcome.FIRST_SUSPECT, wait=BACKOFF_WAIT, set_suspect_since=True),
    ],
)
async def test_register_source_not_called_without_metadata(
    monkeypatch: pytest.MonkeyPatch, decision: RefreshDecision
) -> None:
    rig = _Rig(monkeypatch)
    rig.decision = decision
    await rig.refresher.refresh(_BROWSE_ID)
    assert rig.artwork.calls == []
    assert rig.apply_args["artwork_id"] is None


@pytest.mark.asyncio
async def test_artwork_registered_outside_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch)

    async def register(images: Any, kind: str) -> uuid.UUID:
        rig.engine.events.append("artwork")
        return _ARTWORK_ID

    rig.artwork.register_source = register  # type: ignore[method-assign]
    await rig.refresher.refresh(_BROWSE_ID)
    events = rig.engine.events
    assert events.index("artwork") > events.index("begin", events.index("claim") + 1)
    assert events[events.index("artwork") + 1] == "begin"


@pytest.mark.asyncio
async def test_not_mine_stops_and_reports_claim_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch)
    rig.apply_status = ApplyStatus.NOT_MINE
    result = await rig.refresher.refresh(_BROWSE_ID)
    assert result.status is RefreshRunStatus.CLAIM_LOST


@pytest.mark.asyncio
async def test_unexpected_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(monkeypatch)
    rig.apply_error = RuntimeError("db down")
    result = await rig.refresher.refresh(_BROWSE_ID)
    assert result.status is RefreshRunStatus.FAILED
    assert rig.provider.calls == 1
    assert rig.engine.events.count("apply") == 1
    assert rig.engine.events.count("claim") == 1


# --- needs_refresh -------------------------------------------------------------


_MAX_AGE = timedelta(days=30)


def test_needs_refresh_when_never_fetched() -> None:
    assert needs_refresh(None, _NOW, _MAX_AGE)


def test_needs_refresh_boundaries() -> None:
    assert not needs_refresh(_NOW - _MAX_AGE, _NOW, _MAX_AGE)
    assert needs_refresh(_NOW - _MAX_AGE - timedelta(seconds=1), _NOW, _MAX_AGE)
    assert not needs_refresh(_NOW, _NOW, _MAX_AGE)
