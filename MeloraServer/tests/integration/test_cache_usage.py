"""Contabilidad y desalojo de cachés de Last.fm contra PostgreSQL real. Rol del worker."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
from sqlalchemy import text
import pytest

from melora.lastfm.cache_budget import (
    CHARTS_QUOTA_BYTES,
    GRAPH_QUOTA_BYTES,
    QUOTA_BYTES,
    QUOTA_EVICTION_TARGET,
    category_totals,
)
from melora.lastfm.cache_usage_store import PostgresCacheUsageStore
from melora.lastfm.signal_turn_store import SignalTurnStore
from melora.lastfm.track_duration_store import PostgresTrackDurationStore
from melora.personalization.duration_demand import DurationRequest
from melora.providers.lastfm_client import LastFmClient
from melora.worker.signal_reader import SignalReader
from tests.integration.pacer_support import make_pacer
from tests.integration.test_signal_turns import (  # noqa: F401  (fixture `h`)
    _CREDENTIALS,
    NOW,
    Harness,
    h,
    quiet_user_with_demand,
)

OLD = datetime(1900, 1, 1, tzinfo=timezone.utc)
CATEGORIES = {"loved", "profile", "graph", "charts"}


async def add_tag(h: Harness, tag_key: str, age_days: int, tracks: int = 3) -> None:
    await h.x(
        "INSERT INTO graph_tag (tag_key, tag_name, normalizer_version, last_used_at) "
        "VALUES (:k, 'Rock', 1, :at)",
        k=tag_key,
        at=OLD + timedelta(days=age_days),
    )
    for rank in range(1, tracks + 1):
        await h.x(
            "INSERT INTO graph_tag_track (tag_key, artist_key, title_key, artist_name, title, rank) "
            "VALUES (:k, :a, :t, 'Artista', 'Titulo', :r)",
            k=tag_key,
            a=f"a{rank}",
            t=f"t{rank}",
            r=rank,
        )


async def tag_keys(h: Harness, prefix: str) -> list[str]:
    rows = await h.q("SELECT tag_key FROM graph_tag WHERE tag_key LIKE :p ORDER BY tag_key", p=f"{prefix}%")
    return [row["tag_key"] for row in rows]


async def add_private_rows(h: Harness) -> None:
    guard = await h.user()
    await h.x(
        "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
        "seen_pass, normalizer_version) VALUES (:u, 'loved', '', 'a', 'b', 'A', 0, 1), "
        "(:u, 'recent_track', '', 'c', 'd', 'C', 0, 1)",
        u=guard.user_id,
    )
    await h.x(
        "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:u, 'quick_picks', now())",
        u=guard.user_id,
    )


async def test_measure_writes_the_four_categories(h: Harness) -> None:
    store = PostgresCacheUsageStore(h.worker)
    await add_private_rows(h)
    by_category = await store.measure()
    rows = await h.q("SELECT category, bytes FROM lastfm_cache_usage")
    assert {row["category"] for row in rows} == CATEGORIES
    assert {row["category"]: row["bytes"] for row in rows} == by_category
    assert by_category["loved"] > 0 and by_category["profile"] > 0


async def test_eviction_removes_the_oldest_charts_first_and_stops(h: Harness) -> None:
    prefix = f"s16-{uuid.uuid4().hex[:6]}-"
    for index, key in enumerate(("a", "b", "c")):
        await add_tag(h, prefix + key, age_days=index)
    try:
        measured = await PostgresCacheUsageStore(h.worker).measure()
        before = measured["graph"] + measured["charts"]
        # Umbral un byte por debajo: basta con la fila más antigua de todas las etiquetas.
        evicted = await PostgresCacheUsageStore(h.worker, eviction_threshold_bytes=before - 1).evict()
        assert evicted == {"tag_cache": 1}
        assert await tag_keys(h, prefix) == [prefix + "b", prefix + "c"]
        assert await h.q("SELECT 1 FROM graph_tag_track WHERE tag_key = :k", k=prefix + "a") == []
    finally:
        await h.x("DELETE FROM graph_tag WHERE tag_key LIKE :p", p=f"{prefix}%")


async def test_graph_is_only_touched_after_charts_are_exhausted(h: Harness) -> None:
    artist = f"s16-{uuid.uuid4().hex[:6]}"
    prefix = f"s16-{uuid.uuid4().hex[:6]}-"
    await add_tag(h, prefix + "a", age_days=0)
    await h.x(
        "INSERT INTO graph_artist (artist_key, artist_name, normalizer_version, last_used_at) "
        "VALUES (:k, 'X', 1, :at)",
        k=artist,
        at=OLD,
    )
    try:
        by_category = await PostgresCacheUsageStore(h.worker).measure()
        # Un byte más de lo que hay en `charts`: las etiquetas caen enteras y sólo entonces el grafo.
        threshold = by_category["graph"] - 1
        evicted = await PostgresCacheUsageStore(h.worker, eviction_threshold_bytes=threshold).evict()
        assert evicted["tag_cache"] >= 1 and evicted.get("artist_cache", 0) >= 1
        assert await tag_keys(h, prefix) == []
        assert await h.q("SELECT 1 FROM graph_artist WHERE artist_key = :k", k=artist) == []
    finally:
        await h.x("DELETE FROM graph_tag WHERE tag_key LIKE :p", p=f"{prefix}%")
        await h.x("DELETE FROM graph_artist WHERE artist_key = :k", k=artist)


async def test_eviction_never_touches_private_signals(h: Harness) -> None:
    await add_private_rows(h)
    tag_key = f"s16-{uuid.uuid4().hex[:6]}-x"
    await add_tag(h, tag_key, age_days=0)
    store = PostgresCacheUsageStore(h.worker, eviction_threshold_bytes=0)
    # Umbral 0: se vacía todo lo desalojable de la base. Dentro de una transacción que se deshace, para no
    # llevarse las cachés que otras pruebas dejan (`test_signal_turns` depende de ellas).
    async with h.worker.connect() as connection:
        before = category_totals(await store.measure_sources(connection))
        await store.evict_in(connection)
        after = category_totals(await store.measure_sources(connection))
        await connection.rollback()
    await h.x("DELETE FROM graph_tag WHERE tag_key = :k", k=tag_key)
    assert after["loved"] == before["loved"] > 0
    assert after["profile"] == before["profile"] > 0
    assert after["charts"] == 0 and after["graph"] == 0 and before["charts"] > 0


async def test_over_quota_reads_the_last_measurement(h: Harness) -> None:
    await h.x("DELETE FROM lastfm_cache_usage")
    store = PostgresCacheUsageStore(h.worker, quota_bytes=1)
    try:
        assert await store.over_quota("graph") is False  # sin medición todavía
        await add_private_rows(h)
        await store.measure()
        assert await store.over_quota("graph") and await store.over_quota("charts")
        assert not await store.over_quota("loved") and not await store.over_quota("profile")
    finally:
        await h.x("DELETE FROM lastfm_cache_usage")


async def set_usage(h: Harness, **bytes_by_category: int) -> None:
    await h.x("DELETE FROM lastfm_cache_usage")
    for category, size in bytes_by_category.items():
        await h.x(
            "INSERT INTO lastfm_cache_usage (category, bytes, measured_at) VALUES (:c, :b, now())",
            c=category,
            b=size,
        )


async def test_over_quota_freezes_each_category_by_its_own_quota(h: Harness) -> None:
    store = PostgresCacheUsageStore(h.worker)
    try:
        await set_usage(h, charts=CHARTS_QUOTA_BYTES, graph=1)
        assert await store.over_quota("charts") and not await store.over_quota("graph")
        await set_usage(h, charts=1, graph=GRAPH_QUOTA_BYTES)
        assert await store.over_quota("graph") and not await store.over_quota("charts")
        await set_usage(h, loved=QUOTA_BYTES)  # el total global congela las dos desalojables
        assert await store.over_quota("graph") and await store.over_quota("charts")
        assert not await store.over_quota("loved") and not await store.over_quota("profile")
    finally:
        await h.x("DELETE FROM lastfm_cache_usage")


async def test_private_over_the_cap_does_not_empty_the_shared_caches_and_warns(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    await add_private_rows(h)
    prefix = f"s16-{uuid.uuid4().hex[:6]}-"
    await add_tag(h, prefix + "a", age_days=0)
    try:
        measured = await PostgresCacheUsageStore(h.worker).measure()
        private = measured["loved"] + measured["profile"]
        # Tope global bajo lo privado; el umbral de desalojo sobre lo desalojable (sólo cuenta eso).
        store = PostgresCacheUsageStore(
            h.worker, eviction_threshold_bytes=measured["graph"] + measured["charts"], quota_bytes=private
        )
        with caplog.at_level(logging.WARNING, logger="melora.lastfm.cache_usage_store"):
            result = await store.run_pass()
        assert result.evicted_rows == {}
        assert await tag_keys(h, prefix) == [prefix + "a"]
        warnings = [r.getMessage() for r in caplog.records if "cache_private_over_quota" in r.getMessage()]
        assert warnings and f"private_bytes={private}" in warnings[0]
    finally:
        await h.x("DELETE FROM graph_tag WHERE tag_key LIKE :p", p=f"{prefix}%")
        await h.x("DELETE FROM lastfm_cache_usage")


class FakeQuota:
    def __init__(self, graph: bool) -> None:
        self.graph = graph

    async def over_quota(self, category: str) -> bool:
        return self.graph and category == "graph"


def reader_with_duration_demand(h: Harness, key: tuple[str, str], quota: FakeQuota) -> SignalReader:
    async def demand(user_id):  # noqa: ANN001, ANN202
        return (DurationRequest(key, "Alpha", "Uno"),)

    def handler(request: httpx.Request) -> httpx.Response:
        h.requests.append({name: values[0] for name, values in parse_qs(request.content.decode()).items()})
        return httpx.Response(200, json={"track": {"name": "Uno", "duration": "215000"}})

    return SignalReader(
        SignalTurnStore(h.worker, duration_demand=True),
        h.signals,
        h.gate,
        make_pacer(h.worker, h.pacer_clock),
        LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler))),
        calls_per_turn=3,
        idle_seconds=0.0,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
        duration_demand=demand,
        duration_store=PostgresTrackDurationStore(h.worker),
        quota=quota,
    )


async def test_over_quota_the_reader_does_not_ask_for_graph_data(h: Harness) -> None:
    key = (f"alpha-{uuid.uuid4().hex[:8]}", "uno")
    await quiet_user_with_demand(h, "initial")
    try:
        assert await reader_with_duration_demand(h, key, FakeQuota(graph=True)).run_turn() is False
        assert h.requests == []
        assert await h.q("SELECT 1 FROM graph_track_duration WHERE artist_key = :a", a=key[0]) == []
        # Control: con la cuota libre, el mismo usuario sí pide la duración.
        assert await reader_with_duration_demand(h, key, FakeQuota(graph=False)).run_turn() is True
        assert h.methods() == ["track.getInfo"]
    finally:
        await h.x("DELETE FROM graph_track_duration WHERE artist_key = :a", a=key[0])


async def test_graph_over_its_quota_is_evicted_by_category_and_unfreezes(h: Harness) -> None:
    """Con el umbral global lejos, una categoria sobre su cuota baja sola y `over_quota` deja de congelarla."""
    prefix = f"s16q-{uuid.uuid4().hex[:6]}-"
    await h.x(
        "INSERT INTO graph_artist (artist_key, artist_name, normalizer_version, last_used_at) "
        "SELECT CAST(:p AS text) || g, 'X', 1, CAST(:old AS timestamptz) + make_interval(secs => g) FROM generate_series(1, 20) g",
        p=prefix,
        old=OLD,
    )
    await h.x(
        "INSERT INTO graph_similar_artist (artist_key, similar_key, similar_name, match) "
        "SELECT CAST(:p AS text) || a, 's' || s, 'Similar', 0.5 FROM generate_series(1, 20) a, generate_series(1, 40) s",
        p=prefix,
    )
    try:
        measured = (await PostgresCacheUsageStore(h.worker).measure())["graph"]
        mine = measured - (await graph_bytes_without(h, prefix))
        # La cuota queda bajo lo medido: congelada. Bajar al 90 % libera menos de lo que sembre, asi que solo caen
        # mis filas (las mas antiguas) y no las cachés que otras pruebas dejan.
        quota = measured - mine // 2
        assert mine > 0 and measured - int(quota * QUOTA_EVICTION_TARGET) < mine
        store = PostgresCacheUsageStore(
            h.worker,
            eviction_threshold_bytes=10**12,
            quota_bytes=10**12,
            category_quotas={"graph": quota, "charts": 10**12},
        )
        await store.measure()
        assert await store.over_quota("graph")

        result = await store.run_pass()

        assert result.evicted_rows.get("artist_cache", 0) >= 1
        assert result.by_category["graph"] <= int(quota * QUOTA_EVICTION_TARGET)
        assert not await store.over_quota("graph")
    finally:
        await h.x("DELETE FROM graph_artist WHERE artist_key LIKE :p", p=f"{prefix}%")
        await h.x("DELETE FROM lastfm_cache_usage")


async def graph_bytes_without(h: Harness, prefix: str) -> int:
    """Lo medido en `graph` sin las filas sembradas: se mide dentro de una transaccion que se deshace."""
    store = PostgresCacheUsageStore(h.worker)
    async with h.worker.connect() as connection:
        await connection.execute(
            text("DELETE FROM graph_artist WHERE artist_key LIKE :p"), {"p": f"{prefix}%"}
        )
        sizes = category_totals(await store.measure_sources(connection))
        await connection.rollback()
    return sizes["graph"]


_LISTENBRAINZ_ROWS = (
    "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, last_used_at) "
    "VALUES ('listenbrainz', :k, 'X', 1, :old)",
    "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
    "VALUES ('listenbrainz', :k, 'otro', 'otro', 0.5)",
    "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
    "VALUES ('listenbrainz', :k, :k, 'T', 10)",
    "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, last_used_at) "
    "VALUES ('listenbrainz', :k, 'Rock', 1, :old)",
    "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
    "VALUES ('listenbrainz', :k, :k, 'titulo', 'Artista', 'Titulo', 1)",
    "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, source, "
    "checked_at, expires_at) VALUES ('listenbrainz', :k, 'titulo', 1, 200, 'track_get_info', :old, "
    "now() + interval '30 days')",
)
_LISTENBRAINZ_COUNTS = (
    "SELECT (SELECT count(*) FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k) AS artists, "
    "(SELECT count(*) FROM graph_tag WHERE provider = 'listenbrainz' AND tag_key = :k) AS tags, "
    "(SELECT count(*) FROM graph_track_duration WHERE provider = 'listenbrainz' AND artist_key = :k) AS durations"
)


async def test_listenbrainz_rows_are_neither_counted_nor_evicted_by_the_lastfm_cache(h: Harness) -> None:
    key = f"s7i-{uuid.uuid4().hex[:6]}"
    store = PostgresCacheUsageStore(h.worker, eviction_threshold_bytes=0)
    async with h.worker.connect() as connection:
        before = await store.measure_sources(connection)
        await connection.rollback()
    try:
        for statement in _LISTENBRAINZ_ROWS:
            await h.x(statement, k=key, old=OLD)
        async with h.worker.connect() as connection:
            after = await store.measure_sources(connection)
            # Umbral 0: se desaloja todo lo desalojable de Last.fm; la transacción se deshace.
            evicted = await store.evict_in(connection)
            counts = (await connection.execute(text(_LISTENBRAINZ_COUNTS), {"k": key})).one()
            await connection.rollback()
        for source in ("tag_cache", "artist_cache", "track_duration"):
            assert after[source] == before[source], source
        assert counts.artists == 1 and counts.tags == 1 and counts.durations == 1, (evicted, counts)
    finally:
        for table in ("graph_tag", "graph_artist", "graph_track_duration"):
            await h.x(f"DELETE FROM {table} WHERE provider = 'listenbrainz' AND " + (
                "artist_key = :k" if table != "graph_tag" else "tag_key = :k"), k=key)
