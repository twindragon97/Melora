"""Resolver un candidato de mix (M23b S9d), con dobles. La transacción real es de S9i."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.matching.models import Band, Resolution, ResolutionState
from melora.matching.resolver import Ranking
from melora.personalization import candidate_resolver as module
from melora.personalization.candidate_resolver import (
    CandidateOutcomeKind,
    MixCandidate,
    resolve_candidate,
)
from melora.personalization.ytm_budget_store import ReserveResult, ReserveStatus, ResolutionClass
from melora.providers.errors import ProviderError, RateLimited

KEY = ("artista", "titulo")
TRACK_ID = uuid.uuid4()
CANDIDATE = MixCandidate(key=KEY, artist_name="Artista", title="Titulo", duration_s=200)
RANKING = Ranking(ranked=(), filtered=())
CHOSEN = SimpleNamespace(candidate=SimpleNamespace(video_id="vid"), band=Band.HIGH)


class _Budget:
    def __init__(self, reserve: ReserveResult = ReserveResult(ReserveStatus.GRANTED)) -> None:
        self.reserve = reserve
        self.calls: list[str] = []

    async def try_reserve(self, *, klass: ResolutionClass) -> ReserveResult:
        self.calls.append("reserve")
        self.klass = klass
        return self.reserve

    async def record_rate_limited(self, jitter_fraction: float) -> None:
        self.calls.append(f"rate_limited:{jitter_fraction}")

    async def record_success(self) -> None:
        self.calls.append("success")


class _Memory:
    def __init__(self, log: list[Any]) -> None:
        self.log = log

    async def remember_resolved_on(self, connection: Any, key: Any, track_id: Any) -> None:
        self.log.append(("resolved_on", connection, key, track_id))

    async def remember_no_match(self, key: Any) -> None:
        self.log.append(("no_match", key))

    async def remember_rejected(self, key: Any) -> None:
        self.log.append(("rejected", key))


class _Transaction:
    def __init__(self, connection: object) -> None:
        self.connection = connection

    async def __aenter__(self) -> object:
        return self.connection

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Engine:
    def __init__(self) -> None:
        self.connection = object()

    def begin(self) -> _Transaction:
        return _Transaction(self.connection)


class _Provider:
    def __init__(self, details_error: Exception | None = None) -> None:
        self.details_error = details_error
        self.calls = 0

    async def get_song_details(self, video_id: str) -> object:
        self.calls += 1
        if self.details_error is not None:
            raise self.details_error
        return object()


class _Scenario:
    def __init__(self) -> None:
        self.memory_log: list[Any] = []
        self.budget = _Budget()
        self.engine = _Engine()
        self.provider = _Provider()
        self.ranked: Any = RANKING
        self.decision = Resolution(state=ResolutionState.RESOLVED_AUTO, chosen=CHOSEN)
        self.plan_error: Exception | None = None
        self.prepare_error: Exception | None = None
        self.rank_calls = 0
        self.candidate = CANDIDATE
        self.materialized_on: list[object] = []

    async def run(self, monkeypatch: pytest.MonkeyPatch):
        async def rank(*args: object) -> Any:
            self.rank_calls += 1
            return self.ranked

        def plan(details: object) -> None:
            if self.plan_error is not None:
                raise self.plan_error

        async def prepare(*args: object, **kwargs: object) -> object:
            if self.prepare_error is not None:
                raise self.prepare_error
            return object()

        async def materialize(connection: object, plan_: object) -> Any:
            self.materialized_on.append(connection)
            return SimpleNamespace(track_id=TRACK_ID, kind="created")

        monkeypatch.setattr(module, "rank_candidates", rank)
        monkeypatch.setattr(module, "decide", lambda ranking, settings: self.decision)
        monkeypatch.setattr(module, "plan_materialization", plan)
        monkeypatch.setattr(module, "prepare_materialization_plan", prepare)
        monkeypatch.setattr(module, "materialize_planned_in_background", materialize)
        return await resolve_candidate(
            self.candidate,
            engine=self.engine,  # type: ignore[arg-type]
            provider=self.provider,  # type: ignore[arg-type]
            settings=object(),  # type: ignore[arg-type]
            budget_store=self.budget,  # type: ignore[arg-type]
            memory_store=_Memory(self.memory_log),  # type: ignore[arg-type]
            artwork_store=None,
            jitter_fraction=0.25,
        )


async def test_sin_reserva_no_hay_red_ni_memoria(monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = _Scenario()
    scenario.budget = _Budget(reserve=ReserveResult(ReserveStatus.DENIED))
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.NO_BUDGET
    assert scenario.rank_calls == 0 and scenario.provider.calls == 0
    assert scenario.memory_log == []
    assert scenario.budget.calls == ["reserve"]


async def test_espaciado_devuelve_los_segundos_que_faltan_sin_red_ni_memoria(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    scenario.budget = _Budget(reserve=ReserveResult(ReserveStatus.SPACING, 3.5))
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.SPACING and result.wait_seconds == 3.5
    assert scenario.rank_calls == 0 and scenario.memory_log == []


async def test_metadatos_insuficientes_se_comprueban_antes_de_reservar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    scenario.candidate = MixCandidate(key=KEY, artist_name="Artista", title="  ", duration_s=200)
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.REJECTED
    assert scenario.budget.calls == []  # ni reserva ni racha
    assert scenario.memory_log == [("rejected", KEY)]
    assert scenario.rank_calls == 0


async def test_alta_materializa_y_escribe_resolved_en_la_misma_conexion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.RESOLVED and result.track_id == TRACK_ID
    assert scenario.memory_log == [("resolved_on", scenario.engine.connection, KEY, TRACK_ID)]
    assert scenario.materialized_on == [scenario.engine.connection]
    assert scenario.budget.calls == ["reserve", "success"]


async def test_confianza_media_o_baja_escribe_rejected_sin_catalogo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    scenario.decision = SimpleNamespace(state=ResolutionState.NEEDS_CHOICE, chosen=None)
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.REJECTED
    assert scenario.memory_log == [("rejected", KEY)]
    assert scenario.materialized_on == [] and scenario.provider.calls == 0
    assert scenario.budget.calls == ["reserve", "success"]


async def test_rechazo_del_plan_escribe_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = _Scenario()
    scenario.plan_error = module.MissingDurationError()
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.REJECTED
    assert scenario.memory_log == [("rejected", KEY)]
    assert scenario.materialized_on == []


async def test_sin_candidatos_escribe_no_match(monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = _Scenario()
    scenario.ranked = Resolution(state=ResolutionState.NO_CANDIDATES)
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.NO_MATCH
    assert scenario.memory_log == [("no_match", KEY)]
    assert scenario.budget.calls == ["reserve", "success"]


async def test_transient_del_comparador_no_escribe_memoria_ni_racha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    scenario.ranked = Resolution(state=ResolutionState.TRANSIENT_FAILURE, failure_kind="ProviderError")
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.TRANSIENT
    assert scenario.memory_log == []
    assert scenario.budget.calls == ["reserve"]


@pytest.mark.parametrize("stage", ["details", "prepare"])
async def test_provider_error_en_detalles_o_plan_es_transient(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    scenario = _Scenario()
    if stage == "details":
        scenario.provider = _Provider(details_error=ProviderError("x"))
    else:
        scenario.prepare_error = ProviderError("x")
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.TRANSIENT
    assert scenario.memory_log == []
    assert scenario.budget.calls == ["reserve"]


async def test_rate_limited_del_comparador_llama_al_disyuntor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _Scenario()
    scenario.ranked = Resolution(
        state=ResolutionState.TRANSIENT_FAILURE, failure_kind=RateLimited.__name__
    )
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.RATE_LIMITED
    assert scenario.budget.calls == ["reserve", "rate_limited:0.25"]
    assert scenario.memory_log == []


@pytest.mark.parametrize("stage", ["details", "prepare"])
async def test_rate_limited_relanzado_llama_al_disyuntor(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    scenario = _Scenario()
    if stage == "details":
        scenario.provider = _Provider(details_error=RateLimited("x"))
    else:
        scenario.prepare_error = RateLimited("x")
    result = await scenario.run(monkeypatch)
    assert result.kind is CandidateOutcomeKind.RATE_LIMITED
    assert scenario.budget.calls == ["reserve", "rate_limited:0.25"]
    assert scenario.memory_log == []
