"""Genre mix de punta a punta contra PostgreSQL: snapshot, plan y publicación con la forma real de
`graph_artist_tag` (`tag_key` normalizada, `tag_name` con la grafía de Last.fm, `weight` = count).

Siembra con etiquetas reales:«Power metal», «heavy metal», «metal», «german», «80s», las dos
grafías de «Neue Deutsche Härte», «hard rock», «metalcore», «post-hardcore». Seis semillas S0..S5:

- Power metal {S0,S1,S2}; heavy metal {S0,S1,S2} (Jaccard 1); metal {S0..S3} (Jaccard 0,75): absorbidas por Power metal.
- hard rock {S3,S4,S5}; metalcore {S1,S5}; post-hardcore {S1,S5} (Jaccard 1 con metalcore): una sola.
- «german» y «80s» en las seis: no son género. «Neue Deutsche Haerte»/«härte» en {S2,S4}: un género, cuarto, fuera del tope de 3.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.catalog.normalization import normalize_name
from melora.lastfm.artist_graph import STATUS_OK
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_state_store import PostgresGenerationStateStore
from melora.personalization.genre_mix import select_genre_tags
from melora.personalization.profile_store import PostgresProfileStore
from melora.personalization.tag_demand import wanted_tags_for
from melora.providers.lastfm_signal_parsers import TagTopTrackRow
from tests.integration.test_generation_snapshot_store import load
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (fixture autouse `_clean`)
    _Provider,
    _clean,
    _items,
    _mixes,
    _runner,
    _seed_user,
    _state,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

_TRACKS_PER_TAG = 30

# (nombre de la etiqueta tal como lo escribe Last.fm, count, semillas que la llevan)
_TAGS: list[tuple[str, int, tuple[int, ...]]] = [
    ("Power metal", 100, (0, 1, 2)),
    ("heavy metal", 50, (0, 1, 2)),
    ("metal", 40, (0, 1, 2, 3)),
    ("german", 100, (0, 1, 2, 3, 4, 5)),
    ("80s", 100, (0, 1, 2, 3, 4, 5)),
    ("Neue Deutsche Haerte", 5, (2, 4)),
    ("neue deutsche härte", 5, (2, 4)),
    ("hard rock", 60, (3, 4, 5)),
    ("metalcore", 30, (1, 5)),
    ("post-hardcore", 20, (1, 5)),
]
_ALL_TAG_KEYS = [normalize_name(name) for name, _, _ in _TAGS]
# Etiqueta con pistas en la caché pero que ningún género candidato pide.
_NON_CANDIDATE_TAGS = ["german", "80s", "heavy metal", "metal", "post-hardcore"]
_CANDIDATE_TAG_KEYS = {"power metal", "hard rock", "metalcore", "neue deutsche haerte", "neue deutsche härte"}


async def _wipe_tags(e: E) -> None:  # noqa: F811
    await e.x("DELETE FROM graph_tag WHERE tag_key = ANY(:keys)", keys=_ALL_TAG_KEYS)


@pytest.fixture(autouse=True)
async def _tags_clean(e: E) -> None:  # noqa: F811
    await _wipe_tags(e)
    yield
    await _wipe_tags(e)


async def _seed_genres(e: E, guard, *, cache_tag_tracks: bool = True, known_tracks: bool = True) -> None:  # noqa: F811
    seeds = [e.key(f"Seed{n}") for n in range(6)]
    for name, count, owners in _TAGS:
        for owner in owners:
            await e.x(
                "INSERT INTO graph_artist_tag (artist_key, tag_key, tag_name, weight) VALUES (:a, :k, :n, :w)",
                a=seeds[owner],
                k=normalize_name(name),
                n=name,
                w=count,
            )
    # Pistas conocidas de las semillas (señal `top_track`): sin ellas, y sin caché de etiqueta, el Genre no tiene
    # material y no se planifica.
    # Sólo S0 (Power metal) y S3 (hard rock): con más, los géneros comparten pistas conocidas y el solape cede.
    for n, seed in enumerate(seeds):
        if not known_tracks or n not in (0, 3):
            continue
        await e.x(
            "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, title, "
            "playcount, seen_pass, normalizer_version) VALUES (:u, 'top_track', 'overall', :a, :t, :a, :title, :p, 0, 1)",
            u=guard.user_id,
            a=seed,
            t=f"{seed} hit 0",
            title=f"{seed} hit 0",
            p=50 - n,
        )
    if not cache_tag_tracks:
        return
    store = PostgresTagCacheStore(e.worker)
    due = datetime.now(UTC) + timedelta(days=7)
    for tag_key in {normalize_name(name) for name, _, _ in _TAGS}:
        rows = [
            TagTopTrackRow(f"Band {tag_key} {n}", f"band-{e.tag}-{tag_key}-{n}", f"Song {n}", f"song-{n}", n + 1, 200)
            for n in range(_TRACKS_PER_TAG)
        ]
        await store.record(tag_key, tag_key, STATUS_OK, rows, next_due_at=due)


async def test_el_turno_publica_genre_mix_con_titulo_orden_y_sin_pais_ni_decada(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0)
    await _seed_genres(e, guard)
    runner = _runner(e, _Provider())

    for _ in range(25):
        genre = [m for m in await _mixes(e, guard) if m["kind"] == "genre"]
        if len(genre) >= 3 and (await _state(e, guard))["demand"] == "none":
            break
        await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
        assert await runner.run_once() is True

    genre = sorted((m for m in await _mixes(e, guard) if m["kind"] == "genre"), key=lambda m: m["display_order"])
    titles = [m["title"] for m in genre]
    assert titles == ["Power Metal Mix", "Hard Rock Mix", "Metalcore Mix"], titles
    assert [m["display_order"] for m in genre] == [0, 1, 2]
    assert {m["seed_kind"] for m in genre} == {"tag"}
    sizes = [len(await _items(e, m)) for m in genre]
    assert min(sizes) >= 12, sizes
    # Ni país ni década; las absorbidas por Jaccard tampoco; post-hardcore (casi igual a metalcore) deja una sola.
    assert not any(any(w in t.lower() for w in ("german", "80s", "heavy", "post-hardcore")) for t in titles)
    assert titles.count("Metalcore Mix") == 1
    # Tope de 2 por artista dentro de cada Genre mix: todas las pistas de etiqueta son de artistas distintos.
    for m in genre:
        rows = await e.q(
            "SELECT count(*) AS n FROM mix_item mi JOIN track t ON t.id = mi.track_id "
            "WHERE mi.mix_id = :m AND mi.generation = :g GROUP BY t.primary_artist_id ORDER BY n DESC LIMIT 1",
            m=m["id"],
            g=m["current_generation"],
        )
        assert rows[0]["n"] <= 2


async def test_el_snapshot_lee_las_pistas_solo_de_las_etiquetas_candidatas(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0)
    await _seed_genres(e, guard)

    profile = await PostgresProfileStore(e.worker).load_profile(guard.user_id)
    snapshot = await PostgresGenerationSnapshotStore(e.worker, lastfm_key_configured=True).load(guard.user_id, profile, use_listening_history=True)

    candidates = select_genre_tags(profile, snapshot.artist_tags)
    assert {c.genre_key for c in candidates} == {"power metal", "hard rock", "metalcore", "neue deutsche härte"}
    ndh = next(c for c in candidates if c.genre_key == "neue deutsche härte")
    assert set(ndh.tag_keys) == {"neue deutsche haerte", "neue deutsche härte"}  # las dos grafías, un género
    assert ndh.name == "Neue Deutsche Härte"
    assert set(snapshot.tag_tracks) == _CANDIDATE_TAG_KEYS
    for tag_key in _NON_CANDIDATE_TAGS:
        assert tag_key not in snapshot.tag_tracks
    assert all(len(rows) == _TRACKS_PER_TAG for rows in snapshot.tag_tracks.values())
    assert snapshot.tag_track_names, "faltan los nombres de las pistas de etiqueta"
    # `artist_tags` trae la forma real: tag_name con la grafía de Last.fm.
    names = {t.tag_name for tags in snapshot.artist_tags.values() for t in tags}
    assert {"Power metal", "German", "german"} & names == {"Power metal", "german"}


async def test_con_la_demanda_filling_y_sin_la_bandera_se_piden_las_etiquetas_de_los_genre(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0, demand="filling")
    await _seed_genres(e, guard, cache_tag_tracks=False)
    state = await _state(e, guard)
    assert (state["demand"], state["needs_tag_fill"]) == ("filling", False)
    worker = e.worker

    wanted = await wanted_tags_for(
        guard.user_id,
        state_store=PostgresGenerationStateStore(worker),
        profile_store=PostgresProfileStore(worker),
        snapshot_store=PostgresGenerationSnapshotStore(worker, lastfm_key_configured=True),
        memory_store=PostgresCandidateMemoryStore(worker),
        tag_store=PostgresTagCacheStore(worker),
    )

    # Sin pistas de etiqueta cacheadas sólo se planifican Power metal y hard rock (material conocido propio), pero
    # se piden también las de metalcore, candidato dentro del tope aunque aún sin material.
    assert {tag_key for tag_key, _ in wanted} == {"power metal", "hard rock", "metalcore"}, wanted
    for tag_key in ("german", "80s", "heavy metal", "metal"):
        assert tag_key not in {k for k, _ in wanted}


async def test_sin_pistas_conocidas_ni_cache_se_piden_las_etiquetas_de_los_candidatos(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0, demand="filling")
    await _seed_genres(e, guard, cache_tag_tracks=False, known_tracks=False)
    worker = e.worker

    wanted = await wanted_tags_for(
        guard.user_id,
        state_store=PostgresGenerationStateStore(worker),
        profile_store=PostgresProfileStore(worker),
        snapshot_store=PostgresGenerationSnapshotStore(worker, lastfm_key_configured=True),
        memory_store=PostgresCandidateMemoryStore(worker),
        tag_store=PostgresTagCacheStore(worker),
    )

    # Ningún Genre se planifica (sin material), pero los tres candidatos dentro del tope piden su etiqueta.
    # No: país ni década, absorbidas por Jaccard (heavy metal, metal, post-hardcore) ni la cuarta (fuera del tope).
    assert {tag_key for tag_key, _ in wanted} == {"power metal", "hard rock", "metalcore"}, wanted


async def _publish_three_genres(e: E, guard, runner) -> dict[str, dict]:  # noqa: F811
    for _ in range(25):
        genre = [m for m in await _mixes(e, guard) if m["kind"] == "genre"]
        if len(genre) >= 3 and (await _state(e, guard))["demand"] == "none":
            break
        await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
        assert await runner.run_once() is True
    return {m["title"]: m for m in await _mixes(e, guard) if m["kind"] == "genre"}


async def _expire_and_regenerate(e: E, guard, runner, mix_id) -> None:  # noqa: F811
    await e.x("UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE id = :i", i=mix_id)
    await e.x(
        "UPDATE mix_generation_state SET demand = 'regeneration', cycle_turns = 0, "
        "not_before = now() - interval '1 minute' WHERE user_id = :u",
        u=guard.user_id,
    )
    for _ in range(30):
        assert await runner.run_once() is True
        if (await _state(e, guard))["demand"] == "none":
            return
        await e.x("UPDATE mix_generation_state SET not_before = now() - interval '1 minute' WHERE user_id = :u", u=guard.user_id)
    raise AssertionError(f"la regeneración no se agotó: {await _state(e, guard)}")


async def test_un_genre_vencido_cuya_etiqueta_sigue_siendo_candidata_pero_no_tiene_material_no_se_borra(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0)
    await _seed_genres(e, guard)
    runner = _runner(e, _Provider())
    genres = await _publish_three_genres(e, guard, runner)
    metalcore = genres["Metalcore Mix"]
    # Este turno metalcore no tiene material (sin caché de pistas ni conocidas): no se planifica, pero sigue siendo candidato.
    await e.x("DELETE FROM graph_tag WHERE tag_key = 'metalcore'")

    await _expire_and_regenerate(e, guard, runner, metalcore["id"])

    still = await e.q("SELECT id FROM mix WHERE id = :i", i=metalcore["id"])
    assert still, "un Genre vencido cuya etiqueta sigue siendo candidata se conserva (se reintenta después)"


async def test_un_genre_vencido_cuya_etiqueta_ya_no_es_candidata_se_borra(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0)
    await _seed_genres(e, guard)
    runner = _runner(e, _Provider())
    genres = await _publish_three_genres(e, guard, runner)
    metalcore = genres["Metalcore Mix"]
    await e.x("DELETE FROM graph_artist_tag WHERE tag_key IN ('metalcore', 'post-hardcore')")

    await _expire_and_regenerate(e, guard, runner, metalcore["id"])

    assert await e.q("SELECT id FROM mix WHERE id = :i", i=metalcore["id"]) == []
    assert await e.q("SELECT id FROM mix WHERE id = :i", i=genres["Power Metal Mix"]["id"])


async def test_un_genre_vencido_no_se_borra_si_ninguna_semilla_tiene_etiquetas_cargadas(e: E) -> None:  # noqa: F811
    guard = await _seed_user(e, seeds_count=6, similars_per_seed=0)
    await _seed_genres(e, guard)
    runner = _runner(e, _Provider())
    genres = await _publish_three_genres(e, guard, runner)
    metalcore = genres["Metalcore Mix"]
    # Las etiquetas de las semillas no están (caché vencida o Last.fm caído): no se sabe qué géneros siguen ahí.
    await e.x("DELETE FROM graph_artist_tag WHERE tag_key = ANY(:keys)", keys=_ALL_TAG_KEYS)

    await _expire_and_regenerate(e, guard, runner, metalcore["id"])

    assert await e.q("SELECT id FROM mix WHERE id = :i", i=metalcore["id"]), "R-sG3: sin datos no se borra"
