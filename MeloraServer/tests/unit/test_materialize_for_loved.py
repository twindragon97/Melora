"""M22b: materializar como actor de sistema y sin tope (D-316 Q2).

`materialize_planned_for_loved` y el parámetro `system_actor` de `resolve_queued`, con dobles.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.acquisition import import_batch
from melora.catalog import search_result_materialization as materialization
from melora.catalog.materialization import plan_materialization
from melora.matching import service as service_module
from melora.matching import store
from melora.matching.models import ResolutionState
from melora.matching.service import ResolutionService
from melora.providers.catalog import SongDetails

_USER = uuid.uuid4()
_TRACK = uuid.uuid4()


def _plan() -> Any:
    return plan_materialization(
        SongDetails(
            video_id="dQw4w9WgXcQ",
            title="Shallow",
            author="Lady Gaga",
            duration_s=215,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id=None,
        )
    )


class _Connection:
    async def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        return self._scalars.pop(0)

    def __init__(self, scalars: list[Any]) -> None:
        self._scalars = list(scalars)

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        return None

    def begin_nested(self) -> Any:
        class _Savepoint:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, *_rest: Any) -> bool:
                return False

        return _Savepoint()


def _rig_materialization(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def no_cap(*_args: Any, **_kwargs: Any) -> None:
        calls.append("cap")

    async def resolve_artist(*_args: Any, **_kwargs: Any) -> uuid.UUID:
        return uuid.uuid4()

    async def loved_created(_connection: Any, **_rest: Any) -> None:
        calls.append("loved_created")

    async def loved_reused(_connection: Any, **_rest: Any) -> None:
        calls.append("loved_reused")

    async def user_confirmed(*_args: Any, **_rest: Any) -> None:
        calls.append("search_confirmed")

    async def user_reused(*_args: Any, **_rest: Any) -> None:
        calls.append("search_reused")

    async def live_track(_connection: Any, track_id: uuid.UUID) -> uuid.UUID:
        return track_id

    monkeypatch.setattr(materialization, "_ensure_under_cap", no_cap)
    monkeypatch.setattr(materialization, "resolve_artist_for_insert", resolve_artist)
    monkeypatch.setattr(materialization, "record_loved_sync_created", loved_created)
    monkeypatch.setattr(materialization, "record_loved_sync_reused", loved_reused)
    monkeypatch.setattr(materialization, "record_search_result_confirmed", user_confirmed)
    monkeypatch.setattr(materialization, "record_search_result_reused", user_reused)
    monkeypatch.setattr(materialization, "resolve_live_track_id", live_track)
    return calls


async def test_el_alta_de_loved_no_aplica_tope_y_audita_con_la_accion_loved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _rig_materialization(monkeypatch)
    result = await materialization.materialize_planned_for_loved(
        _Connection([None, uuid.uuid4()]), _plan()  # type: ignore[arg-type]
    )
    assert result.kind == "created"
    assert calls == ["loved_created"]


async def test_la_reutilizacion_de_loved_audita_con_la_accion_loved_reused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _rig_materialization(monkeypatch)
    result = await materialization.materialize_planned_for_loved(
        _Connection([uuid.uuid4()]), _plan()  # type: ignore[arg-type]
    )
    assert result.kind == "reused"
    assert calls == ["loved_reused"]


class _Engine:
    def __init__(self) -> None:
        self.connection = object()

    def connect(self) -> Any:
        return self._context()

    def begin(self) -> Any:
        return self._context()

    def _context(self) -> Any:
        connection = self.connection

        class _Context:
            async def __aenter__(self) -> Any:
                return connection

            async def __aexit__(self, *_rest: Any) -> bool:
                return False

        return _Context()


class _Ranking:
    pass


def _rig_resolve_queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def read_open(connection: Any, resolution_id: Any) -> Any:
        return SimpleNamespace(user_id=_USER, source_reference="ref", target=object())

    async def no_mapping(connection: Any, source_reference: Any) -> None:
        return None

    async def rank(*_args: Any, **_kwargs: Any) -> _Ranking:
        return _Ranking()

    def decide(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            state=ResolutionState.RESOLVED_AUTO,
            chosen=SimpleNamespace(candidate=SimpleNamespace(video_id="dQw4w9WgXcQ")),
            failure_kind=None,
        )

    async def prepare(*_args: Any, **_kwargs: Any) -> Any:
        return _plan()

    async def quota(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on(connection: Any, plan: Any, **kwargs: Any) -> Any:
        calls.append(("on", kwargs))
        return SimpleNamespace(track_id=_TRACK)

    async def for_loved(connection: Any, plan: Any) -> Any:
        calls.append(("loved", {}))
        return SimpleNamespace(track_id=_TRACK)

    async def targets(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def settle(*_args: Any, **_kwargs: Any) -> int:
        return 1

    async def notify(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def request_downloads(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(store, "read_open_import_target", read_open)
    monkeypatch.setattr(store, "find_resolved_mapping", no_mapping)
    monkeypatch.setattr(store, "settle_queued", settle)
    monkeypatch.setattr(import_batch, "list_download_targets", targets)
    monkeypatch.setattr(service_module, "Ranking", _Ranking)
    monkeypatch.setattr(service_module, "rank_candidates", rank)
    monkeypatch.setattr(service_module, "decide", decide)
    monkeypatch.setattr(service_module, "plan_materialization", lambda details: None)
    monkeypatch.setattr(service_module, "prepare_materialization_plan", prepare)
    monkeypatch.setattr(service_module, "lock_active_request_quota", quota)
    monkeypatch.setattr(service_module, "materialize_planned_on", on)
    monkeypatch.setattr(service_module, "materialize_planned_for_loved", for_loved)
    monkeypatch.setattr(service_module, "notify_imports_of_resolutions", notify)
    monkeypatch.setattr(ResolutionService, "_request_import_downloads", request_downloads)
    return calls


def _service() -> ResolutionService:
    async def get_song_details(video_id: str) -> Any:
        return object()

    return ResolutionService(
        engine=_Engine(),  # type: ignore[arg-type]
        provider_factory=lambda: SimpleNamespace(get_song_details=get_song_details),  # type: ignore[arg-type,return-value]
        target_source=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
    )


async def test_resolve_queued_con_system_actor_materializa_como_loved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _rig_resolve_queued(monkeypatch)
    outcome = await _service().resolve_queued(uuid.uuid4(), cap=5, system_actor=True)
    assert calls == [("loved", {})]
    assert outcome.track_id == _TRACK


async def test_resolve_queued_sin_system_actor_materializa_con_el_tope_del_usuario(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _rig_resolve_queued(monkeypatch)
    outcome = await _service().resolve_queued(uuid.uuid4(), cap=5)
    assert calls == [("on", {"user_id": _USER, "session_id": None, "cap": 5})]
    assert outcome.track_id == _TRACK
