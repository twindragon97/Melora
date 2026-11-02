"""`PostgresTagCacheStore` contra PostgreSQL real (M23b S3b-2). Rol del worker; el propietario lee."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from melora.lastfm.artist_graph import STATUS_EMPTY, STATUS_OK, STATUS_UNKNOWN
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.lastfm.track_duration_store import PostgresTrackDurationStore
from melora.personalization.wanted_tags import TagCacheState
from melora.providers.lastfm_signal_parsers import TagTopTrackRow
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

DUE = datetime.now(UTC) + timedelta(days=7)


def top(e: E, title: str, rank: int, duration_s: int | None = None) -> TagTopTrackRow:
    return TagTopTrackRow(f"Ana {e.tag}", f"ana-{e.tag}", title, title.lower(), rank, duration_s)


async def tag_rows(e: E, tag_key: str) -> list[dict]:
    return await e.q("SELECT * FROM lastfm_tag_top_track WHERE tag_key = :k ORDER BY rank", k=tag_key)


async def clean(e: E, tag_key: str) -> None:
    await e.x("DELETE FROM lastfm_tag_cache WHERE tag_key = :k", k=tag_key)  # las filas caen en cascada
    await e.x("DELETE FROM lastfm_track_duration WHERE artist_key = :a", a=f"ana-{e.tag}")


async def test_record_writes_cache_rows_and_positive_durations(e: E) -> None:
    key = f"tag-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    try:
        await store.record(
            key, "Rock", STATUS_OK, [top(e, "Uno", 1, 200), top(e, "Dos", 2, None), top(e, "Tres", 3, 0)], next_due_at=DUE
        )
        cache = await e.q("SELECT * FROM lastfm_tag_cache WHERE tag_key = :k", k=key)
        assert cache[0]["status"] == STATUS_OK and cache[0]["tag_name"] == "Rock"
        assert [row["title"] for row in await tag_rows(e, key)] == ["Uno", "Dos", "Tres"]
        durations = await e.q("SELECT title_key, duration_s FROM lastfm_track_duration WHERE artist_key = :a", a=f"ana-{e.tag}")
        assert [(row["title_key"], row["duration_s"]) for row in durations] == [("uno", 200)]
        assert (await store.cache_state([key]))[key] == TagCacheState(cache[0]["normalizer_version"], cache[0]["next_due_at"])
    finally:
        await clean(e, key)


async def test_duration_from_tag_does_not_overwrite_a_current_one(e: E) -> None:
    key = f"tag-{e.tag}"
    track = (f"ana-{e.tag}", "uno")
    try:
        await PostgresTrackDurationStore(e.worker).record_from_track_info(track, 215)
        await PostgresTagCacheStore(e.worker).record(key, "Rock", STATUS_OK, [top(e, "Uno", 1, 99)], next_due_at=DUE)
        rows = await e.q(
            "SELECT duration_s, source FROM lastfm_track_duration WHERE artist_key = :a AND title_key = :t",
            a=track[0],
            t=track[1],
        )
        assert rows[0]["duration_s"] == 215 and rows[0]["source"] == "track_get_info"
    finally:
        await clean(e, key)


async def test_empty_over_ok_keeps_rows_and_a_second_empty_clears_them(e: E) -> None:
    key = f"tag-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    try:
        await store.record(key, "Rock", STATUS_OK, [top(e, "Uno", 1)], next_due_at=DUE)
        await store.record(key, "Rock", STATUS_EMPTY, [], next_due_at=DUE)
        assert len(await tag_rows(e, key)) == 1
        await store.record(key, "Rock", STATUS_EMPTY, [], next_due_at=DUE)
        assert await tag_rows(e, key) == []
    finally:
        await clean(e, key)


async def test_unknown_status_is_stored_without_rows(e: E) -> None:
    key = f"tag-{e.tag}"
    try:
        await PostgresTagCacheStore(e.worker).record(key, "Nada", STATUS_UNKNOWN, [], next_due_at=DUE)
        rows = await e.q("SELECT status FROM lastfm_tag_cache WHERE tag_key = :k", k=key)
        assert rows[0]["status"] == STATUS_UNKNOWN
        assert await tag_rows(e, key) == []
    finally:
        await clean(e, key)


async def test_artist_tags_read_from_the_graph_heaviest_first(e: E) -> None:
    artist = f"ana-{e.tag}"
    try:
        await e.x(
            "INSERT INTO lastfm_artist_cache (artist_key, artist_name, normalizer_version) VALUES (:a, 'Ana', 1)",
            a=artist,
        )
        for tag_key, name, weight in (("bajo", "Bajo", 10), ("alto", "Alto", 90)):
            await e.x(
                "INSERT INTO lastfm_artist_tag (artist_key, tag_key, tag_name, weight) VALUES (:a, :k, :n, :w)",
                a=artist, k=tag_key, n=name, w=weight,
            )
        tags = (await PostgresTagCacheStore(e.worker).artist_tags([artist, "otro-sin-etiquetas"]))[artist]
        assert [(tag.tag_key, tag.count, tag.tag_name) for tag in tags] == [("alto", 90, "Alto"), ("bajo", 10, "Bajo")]
    finally:
        await e.x("DELETE FROM lastfm_artist_cache WHERE artist_key = :a", a=artist)  # las etiquetas caen en cascada
