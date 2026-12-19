"""Un turno de generación de punta a punta contra PostgreSQL real y con el rol del worker.

Reales: el estado, el perfil, la fotografía, la memoria, la materialización, el presupuesto y el publicador, montados
como en `build_generation_loop_parts`. Falsos: el proveedor de YouTube Music (sin red) y el comparador
(`rank_candidates`/`decide`), que da siempre un Alta con un `video_id` distinto por candidato. El propietario siembra.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from melora.catalog.normalization import normalize_title
from melora.lastfm.artist_graph import STATUS_OK
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.matching.models import Band, ResolutionState
from melora.matching.resolver import Ranking
from melora.matching.settings import MatchingSettings
from melora.personalization import candidate_resolver as resolver_module
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.candidate_resolver import resolve_candidate
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_state_store import PostgresGenerationStateStore
from melora.personalization.generation_turn import GenerationTurnRunner
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.profile_store import PostgresProfileStore
from melora.personalization.recommendation_store import PostgresRecommendationStore
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore
from melora.providers.catalog import SongDetails
from melora.providers.lastfm_signal_parsers import TagTopTrackRow
from tests.integration.seed_playback import TABLAS_DE_CATALOGO
from tests.integration.test_generation_snapshot_store import similar, top_track
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

_SEEDS = 2
_SIMILARS_PER_SEED = 3
_TRACKS_PER_ARTIST = 8
_BUDGET_TOKENS = 500
_RESTORE_BUDGET = (
    "UPDATE ytm_background_budget SET tokens = 20, breaker_open_until = NULL, rate_limited_streak = 0, "
    "refilled_at = now() - interval '1 minute' WHERE id = 1"
)
_DUE_NOW = "UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u"


class _Provider:
    """Proveedor sin red: un vídeo oficial de audio por `video_id`, distinto en cada uno."""

    def __init__(self) -> None:
        self.calls = 0

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls += 1
        return SongDetails(
            video_id=video_id,
            title=f"Song {video_id}",
            author="Test Band",
            duration_s=200,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id=None,
        )


@pytest.fixture(autouse=True)
async def _clean(e: E, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:  # noqa: F811
    await e.x(f"TRUNCATE mix_candidate_resolution, {TABLAS_DE_CATALOGO}")
    await e.x(
        "INSERT INTO ytm_background_budget (id, tokens, refilled_at) VALUES (1, 20, now() - interval '1 minute') "
        "ON CONFLICT (id) DO NOTHING"
    )
    await e.x("UPDATE ytm_background_budget SET tokens = :t WHERE id = 1", t=_BUDGET_TOKENS)

    counter = iter(range(1, 100_000))

    async def rank(*args: object) -> Any:
        return Ranking(ranked=(), filtered=())

    def decide(ranking: object, settings: object) -> Any:
        chosen = SimpleNamespace(candidate=SimpleNamespace(video_id=f"vid{next(counter):08d}"), band=Band.HIGH)
        return SimpleNamespace(state=ResolutionState.RESOLVED_AUTO, chosen=chosen)

    monkeypatch.setattr(resolver_module, "rank_candidates", rank)
    monkeypatch.setattr(resolver_module, "decide", decide)
    yield
    await e.x("DELETE FROM graph_track_duration WHERE artist_key LIKE :p", p=f"%{e.tag}%")
    await e.x("DELETE FROM graph_tag WHERE tag_key LIKE :p", p=f"%{e.tag}%")  # las filas caen en cascada
    await e.x(f"TRUNCATE mix_candidate_resolution, {TABLAS_DE_CATALOGO}")
    await e.x(_RESTORE_BUDGET)


def _runner(  # noqa: F811
    e: E, provider: _Provider, *, resolve_wrapper: Any = None, with_recommendations: bool = False
) -> GenerationTurnRunner:
    engine = e.worker
    memory_store = PostgresCandidateMemoryStore(engine)
    resolve: Any = functools.partial(
        resolve_candidate,
        engine=engine,
        provider=provider,
        settings=MatchingSettings(),
        budget_store=PostgresYtmBudgetStore(engine, resolutions_per_hour=1, capacity=_BUDGET_TOKENS, min_interval_seconds=0),
        memory_store=memory_store,
        artwork_store=None,
    )
    if resolve_wrapper is not None:
        resolve = resolve_wrapper(resolve)
    return GenerationTurnRunner(
        state_store=PostgresGenerationStateStore(engine),
        profile_store=PostgresProfileStore(engine),
        snapshot_store=PostgresGenerationSnapshotStore(engine, lastfm_key_configured=True),
        memory_store=memory_store,
        publisher=PostgresMixPublisherStore(engine),
        resolve=resolve,
        jitter=lambda: 0.0,
        tag_store=PostgresTagCacheStore(engine),
        recommendation_store=PostgresRecommendationStore(engine) if with_recommendations else None,
    )


async def _seed_user(  # noqa: PLR0913
    e: E,  # noqa: F811
    *,
    durations: bool = True,
    demand: str = "initial",
    seeds_count: int = _SEEDS,
    similars_per_seed: int = _SIMILARS_PER_SEED,
    tracks_per_artist: int = _TRACKS_PER_ARTIST,
    seed_tags: int = 0,
):
    guard = await e.rdy(engine="ready")
    seeds = [e.key(f"Seed{n}") for n in range(seeds_count)]
    await e.put_signals(guard, [("top_artist", "overall", key, "", 1000 - n) for n, key in enumerate(seeds)])
    artists: list[str] = []
    for seed in seeds:
        await e.graph(seed, similars=0, tags=seed_tags)
        artists.append(seed)
        for index in range(similars_per_seed):
            other = f"{seed} sim{index}"
            await e.graph(other, similars=0, tags=0)
            await similar(e, seed, other, 0.9 - index * 0.1)
            artists.append(other)
    for artist in artists:
        for rank in range(tracks_per_artist):
            title = f"{artist} hit {rank}"
            await top_track(e, artist, title, rank + 1)
            if durations:
                await e.x(
                    "INSERT INTO graph_track_duration (artist_key, title_key, normalizer_version, duration_s, "
                    "source, checked_at, expires_at) VALUES (:a, :t, 1, 200, 'track_get_info', now(), "
                    "now() + interval '30 days')",
                    a=artist,
                    t=normalize_title(title),
                )
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, :d, now() - interval '1 minute') "
        "ON CONFLICT (user_id) DO UPDATE SET demand = :d, not_before = now() - interval '1 minute'",
        u=guard.user_id,
        d=demand,
    )
    return guard


async def _mixes(e: E, guard) -> list[dict]:  # noqa: F811
    return [dict(r) for r in await e.q("SELECT * FROM mix WHERE user_id = :u ORDER BY kind, slot", u=guard.user_id)]


async def _items(e: E, mix: dict) -> list[Any]:  # noqa: F811
    rows = await e.q(
        "SELECT track_id FROM mix_item WHERE mix_id = :m AND generation = :g ORDER BY position",
        m=mix["id"],
        g=mix["current_generation"],
    )
    return [r["track_id"] for r in rows]


async def _state(e: E, guard) -> dict:  # noqa: F811
    return dict((await e.q("SELECT * FROM mix_generation_state WHERE user_id = :u", u=guard.user_id))[0])


async def _budget_tokens(e: E) -> float:  # noqa: F811
    return float((await e.q("SELECT tokens FROM ytm_background_budget WHERE id = 1"))[0]["tokens"])


async def _until_mix(e: E, runner: GenerationTurnRunner, guard, *, max_turns: int = 6) -> int:  # noqa: F811
    """Turnos hasta que existe algún mix; devuelve cuántos hicieron falta."""
    for turn in range(1, max_turns + 1):
        await e.x(_DUE_NOW, u=guard.user_id)
        assert await runner.run_once() is True
        if await _mixes(e, guard):
            return turn
    raise AssertionError(f"ningún mix tras {max_turns} turnos; estado={await _state(e, guard)}")


async def test_primer_mix_publica_en_el_catalogo_y_deja_ready(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e)
    runner = _runner(e, _Provider())

    await _until_mix(e, runner, guard)

    mixes = await _mixes(e, guard)
    assert mixes
    sizes = [len(await _items(e, mix)) for mix in mixes]
    assert max(sizes) >= 12
    state = await _state(e, guard)
    assert state["last_outcome"] == "published"
    readiness = await e.row(guard)
    assert (readiness["engine_state"], readiness["published_state"]) == ("ready", "ready")
    track_ids = [t for mix in mixes for t in await _items(e, mix)]
    in_catalog = await e.q("SELECT id FROM track WHERE id = ANY(:ids)", ids=track_ids)
    assert {r["id"] for r in in_catalog} == set(track_ids)
    memory = await e.q("SELECT outcome FROM mix_candidate_resolution")
    assert memory and {r["outcome"] for r in memory} == {"resolved"}


async def test_los_turnos_posteriores_llenan_al_final_sin_tocar_generated_at(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e)
    runner = _runner(e, _Provider())
    await _until_mix(e, runner, guard)
    before = {m["id"]: (m["generated_at"], await _items(e, m)) for m in await _mixes(e, guard)}
    assert (await _state(e, guard))["demand"] != "none", "sembrado demasiado pequeño: no queda nada que llenar"

    # Cada turno resuelve 10 candidatos de la cola, que no tienen por qué ser del mix ya publicado: se sigue hasta
    # que la demanda se agota.
    for _ in range(6):
        if (await _state(e, guard))["demand"] == "none":
            break
        await e.x(_DUE_NOW, u=guard.user_id)
        assert await runner.run_once() is True

    assert (await _state(e, guard))["demand"] == "none"
    after = {m["id"]: (m["generated_at"], await _items(e, m)) for m in await _mixes(e, guard)}
    assert set(before) <= set(after)
    assert any(len(after[mix_id][1]) > len(before[mix_id][1]) for mix_id in before), "ningún mix publicado ganó pistas"
    for mix_id in before:
        assert after[mix_id][0] == before[mix_id][0]
        assert after[mix_id][1][: len(before[mix_id][1])] == before[mix_id][1]


async def test_regeneracion_publica_una_vez_y_despues_llena_por_el_final(e: E) -> None:  # noqa: F811
    """Un mix vencido se regenera en un turno con 12 o más y en los siguientes crece por el final, con la misma
    generación y el mismo `generated_at`, sin publicar `N+2`."""
    guard = await _seed_user(e)
    runner = _runner(e, _Provider())
    await _until_mix(e, runner, guard)
    for _ in range(6):
        if (await _state(e, guard))["demand"] == "none":
            break
        await e.x(_DUE_NOW, u=guard.user_id)
        assert await runner.run_once() is True
    assert (await _state(e, guard))["demand"] == "none"
    first_generation = {m["id"]: m["current_generation"] for m in await _mixes(e, guard)}

    await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
    await e.x(
        "UPDATE mix_generation_state SET demand = 'regeneration', cycle_turns = 0, "
        "not_before = now() - interval '1 minute' WHERE user_id = :u",
        u=guard.user_id,
    )
    assert await runner.run_once() is True
    regenerated = {
        m["id"]: (m["generated_at"], await _items(e, m))
        for m in await _mixes(e, guard)
        if m["current_generation"] == first_generation[m["id"]] + 1
    }
    assert regenerated, "ningún mix vencido se regeneró en el primer turno"
    # Con este sembrado la regeneración se completa en un turno y la demanda se agota. Un ciclo que sigue pendiente
    # (mixes sin llenar del todo) deja la demanda en `regeneration`; se reproduce poniéndola así.
    for _ in range(2):
        await e.x(
            "UPDATE mix_generation_state SET demand = 'regeneration', "
            "not_before = now() - interval '1 minute' WHERE user_id = :u",
            u=guard.user_id,
        )
        assert await runner.run_once() is True

    for mix in await _mixes(e, guard):
        if mix["id"] in regenerated:
            generated_at, items = regenerated[mix["id"]]
            assert mix["current_generation"] == first_generation[mix["id"]] + 1, "se publicó N+2"
            assert mix["generated_at"] == generated_at
            assert (await _items(e, mix))[: len(items)] == items


async def test_todo_sin_duracion_registra_awaiting_y_no_cuenta_ni_gasta(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, durations=False)
    provider = _Provider()
    runner = _runner(e, provider)
    tokens_before = await _budget_tokens(e)

    assert await runner.run_once() is True

    state = await _state(e, guard)
    assert state["last_outcome"] == "awaiting_duration"
    assert state["cycle_turns"] == 0
    assert state["demand"] == "initial"
    assert provider.calls == 0
    assert await _budget_tokens(e) >= tokens_before
    assert await _mixes(e, guard) == []


async def test_si_el_vinculo_desaparece_antes_de_publicar_el_turno_publica_igual(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e)
    armed = False

    def drop_link_when_armed(resolve: Any) -> Any:
        dropped = False

        async def wrapper(candidate: Any, *, jitter_fraction: float) -> Any:
            nonlocal dropped
            if armed and not dropped:
                dropped = True
                await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
            return await resolve(candidate, jitter_fraction=jitter_fraction)

        return wrapper

    runner = _runner(e, _Provider(), resolve_wrapper=drop_link_when_armed)
    # El primer turno resuelve 10 y no alcanza las 12 pistas: no publica. El segundo sí llegaría a publicar.
    await e.x(_DUE_NOW, u=guard.user_id)
    assert await runner.run_once() is True
    assert await _mixes(e, guard) == []
    assert (await _state(e, guard))["cycle_turns"] == 1
    armed = True
    await e.x(_DUE_NOW, u=guard.user_id)

    assert await runner.run_once() is True

    assert await e.q("SELECT 1 FROM lastfm_link WHERE user_id = :u", u=guard.user_id) == []
    assert await _mixes(e, guard) != []  # la guarda es la cuenta, no el vínculo: el turno publica
    assert (await _state(e, guard))["last_outcome"] == "published"


async def test_cuenta_corta_publica_a_doce_con_el_relleno_y_no_pasa_de_doce(e: E) -> None:  # noqa: F811
    # Un solo artista con 5 pistas: el Daily se queda en 5 con lo normal y sólo el relleno por etiquetas lo sube.
    guard = await _seed_user(e, seeds_count=1, similars_per_seed=0, tracks_per_artist=5, seed_tags=1)
    seed = e.key("Seed0")
    rows = [
        TagTopTrackRow(f"Filler {n}", f"filler-{e.tag}-{n}", f"Hit {n}", f"hit-{n}", n + 1, 200) for n in range(60)
    ]
    await PostgresTagCacheStore(e.worker).record(
        f"{seed}-t0", "rock", STATUS_OK, rows, next_due_at=datetime.now(UTC) + timedelta(days=7)
    )
    runner = _runner(e, _Provider())

    for _ in range(10):
        if (await _state(e, guard))["demand"] == "none":
            break
        await e.x(_DUE_NOW, u=guard.user_id)
        assert await runner.run_once() is True

    assert (await _state(e, guard))["demand"] == "none"
    sizes = [len(await _items(e, mix)) for mix in await _mixes(e, guard)]
    # Daily y Discovery se rellenan (Deep Cuts no, y con 4 pistas no llega a publicarse); ninguno pasa de 12.
    assert sizes and set(sizes) == {12}, sizes
    assert {mix["kind"] for mix in await _mixes(e, guard)} <= {"daily", "discovery"}


async def test_tras_publicar_un_daily_hay_quick_picks_guardadas_de_pistas_del_catalogo(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e)
    runner = _runner(e, _Provider(), with_recommendations=True)

    await _until_mix(e, runner, guard)

    assert any(mix["kind"] == "daily" for mix in await _mixes(e, guard))
    picks = [
        row["track_id"]
        for row in await e.q(
            "SELECT track_id FROM recommendation_item WHERE user_id = :u AND surface = 'quick_picks' ORDER BY position",
            u=guard.user_id,
        )
    ]
    assert 4 <= len(picks) <= 10
    assert len(set(picks)) == len(picks)
    in_catalog = await e.q("SELECT id FROM track WHERE id = ANY(:ids)", ids=picks)
    assert {r["id"] for r in in_catalog} == set(picks)


async def test_sin_demanda_no_se_reclama_a_nadie(e: E) -> None:  # noqa: F811
    await _seed_user(e, demand="none")
    runner = _runner(e, _Provider())

    assert await runner.run_once() is False


async def test_todo_publicado_y_lleno_cierra_la_demanda_sin_gastar_fichas(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, demand="initial")
    artist = await e.artist(e.name("Full Band"))
    tracks = [await e.track(artist, f"Full {n}") for n in range(25)]
    # Se siembran todos los huecos posibles del plan (Daily 1-6, Discovery, Deep Cuts), publicados y llenos.
    for kind, slot in [("daily", n) for n in range(1, 7)] + [("discovery", 0), ("deep_cuts", 0)]:
        mix_id = uuid.uuid4()
        await e.x(
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
            "VALUES (:id, :u, :k, :s, 1, now(), false, now() + interval '1 day')",
            id=mix_id,
            u=guard.user_id,
            k=kind,
            s=slot,
        )
        for position, track_id in enumerate(tracks):
            await e.x(
                "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, :p, :t)",
                m=mix_id,
                p=position,
                t=track_id,
            )
    provider = _Provider()
    runner = _runner(e, provider)
    tokens_before = await _budget_tokens(e)

    assert await runner.run_once() is True

    assert (await _state(e, guard))["demand"] == "none"
    assert provider.calls == 0
    assert await e.q("SELECT 1 FROM mix_candidate_resolution") == []
    assert await _budget_tokens(e) >= tokens_before



async def test_las_muertas_frescas_no_acortan_la_regeneracion(e: E) -> None:  # noqa: F811
    """En una regeneración la rotación pone delante las frescas (las de fuera de las dos últimas generaciones),
    que son sobre todo las que fallaron. Sembrado, por cada uno de los 8 artistas del plan: ranks 0-2 en el Daily
    publicado (generación 1), ranks 3-5 `rejected` en la memoria (muertas, sin `track_id`, justo las frescas que van
    delante) y ranks 6-8 en el catálogo sin publicar (válidas). El tope por artista del Daily es 3, así que sin
    descontar las muertas los 3 huecos de cada artista los ocupan ellas y la generación nueva sale vacía; con el
    descuento entran las 24 válidas de detrás (8 artistas x 3)."""
    guard = await _seed_user(e, demand="regeneration", tracks_per_artist=9)
    artist_keys = sorted(
        r["artist_key"]
        for r in await e.q("SELECT DISTINCT artist_key FROM graph_track_duration WHERE artist_key LIKE :p", p=f"%{e.tag}%")
    )
    assert len(artist_keys) == 8
    mix_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:id, :u, 'daily', 1, 1, now() - interval '2 days', false, now() - interval '1 minute')",
        id=mix_id,
        u=guard.user_id,
    )
    store = PostgresCandidateMemoryStore(e.worker)
    published: list[Any] = []
    valid_fresh: set[Any] = set()
    for key in artist_keys:
        artist_id = await e.artist(key)
        for rank in range(9):
            title = f"{key} hit {rank}"
            if 3 <= rank <= 5:
                await store.remember_rejected((key, normalize_title(title)))
                continue
            track_id = await e.track(artist_id, title)
            if rank < 3:
                published.append(track_id)
            else:
                valid_fresh.add(track_id)
    for position, track_id in enumerate(published):
        await e.x(
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, :p, :t)",
            m=mix_id,
            p=position,
            t=track_id,
        )
    runner = _runner(e, _Provider())

    assert await runner.run_once() is True

    daily = next(m for m in await _mixes(e, guard) if m["kind"] == "daily")
    assert daily["current_generation"] == 2, "la regeneración no publicó"
    assert set(await _items(e, daily)) == valid_fresh
