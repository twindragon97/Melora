"""`resolve_candidate` (M23b S9i) contra PostgreSQL real y con el rol del worker.

Reales: la base, la materialización, la memoria y el presupuesto. Falsos: el proveedor (sin red) y, como en
las unitarias, el comparador (`rank_candidates`/`decide`), que no es lo que se prueba aquí.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import AuditAction
from melora.catalog.normalization import NORMALIZER_VERSION
from melora.data.migrate import apply_migrations
from melora.matching.models import Band, Resolution, ResolutionState
from melora.matching.resolver import Ranking
from melora.matching.settings import MatchingSettings
from melora.personalization import candidate_resolver as module
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.candidate_resolver import (
    CandidateOutcomeKind,
    MixCandidate,
    resolve_candidate,
)
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore
from melora.platform.config import Settings
from melora.providers.catalog import SongDetails
from tests.integration.seed_playback import TABLAS_DE_CATALOGO

_KEY = ("rick astley", "never gonna give you up")
_CANDIDATE = MixCandidate(
    key=_KEY, artist_name="Rick Astley", title="Never Gonna Give You Up", duration_s=213
)
_CHOSEN = SimpleNamespace(candidate=SimpleNamespace(video_id="dQw4w9WgXcQ"), band=Band.HIGH)
_HIGH = SimpleNamespace(state=ResolutionState.RESOLVED_AUTO, chosen=_CHOSEN)
_MEDIUM = SimpleNamespace(state=ResolutionState.NEEDS_CHOICE, chosen=None)
_CREATED = AuditAction.CATALOG_MIX_CANDIDATE_CREATED.value
_TTL_SLACK = timedelta(minutes=5)
_THIRTY_DAYS = timedelta(days=30)

_RESTORE = (
    "UPDATE ytm_background_budget SET tokens = 20, breaker_open_until = NULL, rate_limited_streak = 0, "
    "refilled_at = now() - interval '1 minute' WHERE id = 1"
)
# 1 resolución/hora: el rellenado en el minuto de atraso es ~0,02 tokens, así que 10 tokens baja a ~9.
_TOKENS_BEFORE = 10
_STREAK_BEFORE = 3


async def _owner_run(settings: Settings, sql: str, params: dict[str, Any] | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()] if result.returns_rows else []
    finally:
        await engine.dispose()


async def _reset(settings: Settings) -> None:
    await _owner_run(settings, f"TRUNCATE audit_event, user_tombstone, security_journal_entry, {TABLAS_DE_CATALOGO}")
    await _owner_run(
        settings,
        "INSERT INTO ytm_background_budget (id, tokens, refilled_at) "
        "VALUES (1, 20, now() - interval '1 minute') ON CONFLICT (id) DO NOTHING",
    )
    await _owner_run(settings, _RESTORE)


@pytest.fixture(autouse=True)
async def _clean_database(test_db_env: Settings):
    await apply_migrations()
    await _reset(test_db_env)
    await _owner_run(
        test_db_env,
        "UPDATE ytm_background_budget SET tokens = :t, rate_limited_streak = :s WHERE id = 1",
        {"t": _TOKENS_BEFORE, "s": _STREAK_BEFORE},
    )
    yield
    await _reset(test_db_env)


@pytest.fixture
async def worker_engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


class _Provider:
    """Proveedor sin red: sólo `get_song_details`, con un vídeo oficial de audio y sin canal de artista."""

    def __init__(self) -> None:
        self.calls = 0

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls += 1
        return SongDetails(
            video_id=video_id,
            title="Never Gonna Give You Up",
            author="Rick Astley",
            duration_s=213,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id=None,
        )


class _Harness:
    def __init__(
        self, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, ranked: Any, decision: Any
    ) -> None:
        self.engine = engine
        self.provider = _Provider()
        self.budget = PostgresYtmBudgetStore(engine, resolutions_per_hour=1, min_interval_seconds=0)
        self.memory = PostgresCandidateMemoryStore(engine)

        async def rank(*args: object) -> Any:
            return ranked

        monkeypatch.setattr(module, "rank_candidates", rank)
        monkeypatch.setattr(module, "decide", lambda ranking, settings: decision)

    async def run(self):
        return await resolve_candidate(
            _CANDIDATE,
            engine=self.engine,
            provider=self.provider,  # type: ignore[arg-type]
            settings=MatchingSettings(),
            budget_store=self.budget,
            memory_store=self.memory,
            artwork_store=None,
            jitter_fraction=0.0,
        )


_RANKING = Ranking(ranked=(), filtered=())


async def _budget_row(settings: Settings) -> dict[str, Any]:
    return (
        await _owner_run(
            settings,
            "SELECT tokens, rate_limited_streak, breaker_open_until, "
            "breaker_open_until > now() AS breaker_is_open FROM ytm_background_budget WHERE id = 1",
        )
    )[0]


async def _memory_rows(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(
        settings,
        "SELECT artist_key, title_key, normalizer_version, outcome, track_id, "
        "expires_at - now() AS ttl, expires_at FROM mix_candidate_resolution",
    )


async def _track_count(settings: Settings) -> int:
    return (await _owner_run(settings, "SELECT count(*) AS n FROM track"))[0]["n"]


async def _audit_rows(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(
        settings,
        "SELECT action, actor_kind, actor_user_id FROM audit_event WHERE action <> 'audit.started'",
    )


async def test_el_alta_crea_la_pista_la_memoria_resolved_y_cobra_una_reserva(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(worker_engine, monkeypatch, _RANKING, _HIGH)

    outcome = await harness.run()

    assert outcome.kind is CandidateOutcomeKind.RESOLVED
    tracks = await _owner_run(test_db_env, "SELECT id FROM track")
    assert [row["id"] for row in tracks] == [outcome.track_id]
    (memory,) = await _memory_rows(test_db_env)
    assert memory["outcome"] == "resolved"
    assert memory["track_id"] == outcome.track_id
    assert memory["expires_at"] is None
    assert memory["normalizer_version"] == NORMALIZER_VERSION
    assert [(r["action"], r["actor_kind"], r["actor_user_id"]) for r in await _audit_rows(test_db_env)] == [
        (_CREATED, "system", None)
    ]
    budget = await _budget_row(test_db_env)
    assert _TOKENS_BEFORE - 1 <= budget["tokens"] < _TOKENS_BEFORE - 0.9
    assert budget["rate_limited_streak"] == 0


async def test_si_falla_la_memoria_la_pista_no_queda_creada(
    test_db_env: Settings, worker_engine: AsyncIterator[AsyncEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(worker_engine, monkeypatch, _RANKING, _HIGH)  # type: ignore[arg-type]

    async def failing(*args: object, **kwargs: object) -> None:
        raise RuntimeError("memoria caída")

    monkeypatch.setattr(PostgresCandidateMemoryStore, "remember_resolved_on", failing)

    with pytest.raises(RuntimeError, match="memoria caída"):
        await harness.run()

    assert await _track_count(test_db_env) == 0
    assert await _memory_rows(test_db_env) == []
    assert await _audit_rows(test_db_env) == []


@pytest.mark.parametrize(
    ("ranked", "decision", "kind"),
    [
        (Resolution(state=ResolutionState.NO_CANDIDATES), None, CandidateOutcomeKind.NO_MATCH),
        (_RANKING, _MEDIUM, CandidateOutcomeKind.REJECTED),
    ],
)
async def test_no_match_y_rejected_caducan_a_los_30_dias_y_decided_las_devuelve(
    test_db_env: Settings,
    worker_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    ranked: Any,
    decision: Any,
    kind: CandidateOutcomeKind,
) -> None:
    harness = _Harness(worker_engine, monkeypatch, ranked, decision)

    outcome = await harness.run()

    assert outcome.kind is kind
    (memory,) = await _memory_rows(test_db_env)
    assert memory["outcome"] == kind.value
    assert memory["track_id"] is None
    assert abs(memory["ttl"] - _THIRTY_DAYS) < _TTL_SLACK
    hits = await harness.memory.decided([_KEY])
    assert hits[_KEY].outcome == kind.value
    assert await _track_count(test_db_env) == 0
    assert (await _budget_row(test_db_env))["rate_limited_streak"] == 0


async def test_un_fallo_transitorio_no_deja_memoria_pero_cuesta_una_reserva(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    transient = Resolution(state=ResolutionState.TRANSIENT_FAILURE, failure_kind="ProviderError")
    harness = _Harness(worker_engine, monkeypatch, transient, None)

    outcome = await harness.run()

    assert outcome.kind is CandidateOutcomeKind.TRANSIENT
    assert await _memory_rows(test_db_env) == []
    budget = await _budget_row(test_db_env)
    assert _TOKENS_BEFORE - 1 <= budget["tokens"] < _TOKENS_BEFORE - 0.9
    # Un transitorio que no es 429 no pone la racha a cero.
    assert budget["rate_limited_streak"] == _STREAK_BEFORE


async def test_rate_limited_abre_el_disyuntor_y_la_siguiente_llamada_no_llega_al_proveedor(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _owner_run(test_db_env, "UPDATE ytm_background_budget SET rate_limited_streak = 0 WHERE id = 1")
    limited = Resolution(state=ResolutionState.TRANSIENT_FAILURE, failure_kind="RateLimited")
    harness = _Harness(worker_engine, monkeypatch, limited, None)

    first = await harness.run()
    budget = await _budget_row(test_db_env)
    second = await harness.run()

    assert first.kind is CandidateOutcomeKind.RATE_LIMITED
    assert budget["breaker_is_open"] is True
    assert budget["rate_limited_streak"] == 1
    assert second.kind is CandidateOutcomeKind.NO_BUDGET
    assert harness.provider.calls == 0
    assert await _memory_rows(test_db_env) == []


async def test_remember_resolved_convierte_una_fila_rejected_en_resolved(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(worker_engine, monkeypatch, _RANKING, _HIGH)
    await harness.memory.remember_rejected(_KEY)
    assert (await _memory_rows(test_db_env))[0]["outcome"] == "rejected"
    track_id = (await harness.run()).track_id  # la reserva entra: la memoria no se consulta aquí

    # La pista ya existe (la acaba de dar de alta el paso anterior): se reescribe a mano la fila.
    await harness.memory.remember_rejected(_KEY)
    async with worker_engine.begin() as connection:
        await harness.memory.remember_resolved_on(connection, _KEY, track_id)  # type: ignore[arg-type]

    (memory,) = await _memory_rows(test_db_env)
    assert (memory["outcome"], memory["track_id"], memory["expires_at"]) == ("resolved", track_id, None)


async def test_ninguna_fila_escrita_lleva_usuario(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(worker_engine, monkeypatch, _RANKING, _HIGH)
    outcome = await harness.run()
    assert outcome.kind is CandidateOutcomeKind.RESOLVED

    columns = await _owner_run(
        test_db_env,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'mix_candidate_resolution' AND column_name LIKE '%user%'",
    )
    assert columns == []
    audit = await _audit_rows(test_db_env)
    assert audit
    assert all(row["actor_user_id"] is None for row in audit)
