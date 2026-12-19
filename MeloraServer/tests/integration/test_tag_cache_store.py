"""`PostgresTagCacheStore` contra PostgreSQL real. Rol del worker; el propietario lee."""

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
    return await e.q("SELECT * FROM graph_tag_track WHERE tag_key = :k ORDER BY rank", k=tag_key)


async def clean(e: E, tag_key: str) -> None:
    await e.x("DELETE FROM graph_tag WHERE tag_key = :k", k=tag_key)  # las filas caen en cascada
    await e.x("DELETE FROM graph_track_duration WHERE artist_key = :a", a=f"ana-{e.tag}")


async def test_record_writes_cache_rows_and_positive_durations(e: E) -> None:
    key = f"tag-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    try:
        await store.record(
            key, "Rock", STATUS_OK, [top(e, "Uno", 1, 200), top(e, "Dos", 2, None), top(e, "Tres", 3, 0)], next_due_at=DUE
        )
        cache = await e.q("SELECT * FROM graph_tag WHERE tag_key = :k", k=key)
        assert cache[0]["status"] == STATUS_OK and cache[0]["tag_name"] == "Rock"
        assert [row["title"] for row in await tag_rows(e, key)] == ["Uno", "Dos", "Tres"]
        durations = await e.q("SELECT title_key, duration_s FROM graph_track_duration WHERE artist_key = :a", a=f"ana-{e.tag}")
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
            "SELECT duration_s, source FROM graph_track_duration WHERE artist_key = :a AND title_key = :t",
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
        rows = await e.q("SELECT status FROM graph_tag WHERE tag_key = :k", k=key)
        assert rows[0]["status"] == STATUS_UNKNOWN
        assert await tag_rows(e, key) == []
    finally:
        await clean(e, key)


async def test_artist_tags_read_from_the_graph_heaviest_first(e: E) -> None:
    artist = f"ana-{e.tag}"
    try:
        await e.x(
            "INSERT INTO graph_artist (artist_key, artist_name, normalizer_version) VALUES (:a, 'Ana', 1)",
            a=artist,
        )
        for tag_key, name, weight in (("bajo", "Bajo", 10), ("alto", "Alto", 90)):
            await e.x(
                "INSERT INTO graph_artist_tag (artist_key, tag_key, tag_name, weight) VALUES (:a, :k, :n, :w)",
                a=artist, k=tag_key, n=name, w=weight,
            )
        tags = (
            await PostgresTagCacheStore(e.worker).artist_tags([artist, "otro-sin-etiquetas"], readable=("lastfm",))
        )[artist]
        assert [(tag.tag_key, tag.count, tag.tag_name) for tag in tags] == [("alto", 90, "Alto"), ("bajo", 10, "Bajo")]
    finally:
        await e.x("DELETE FROM graph_artist WHERE artist_key = :a", a=artist)  # las etiquetas caen en cascada


async def test_artist_tags_only_come_from_the_readable_providers(e: E) -> None:
    artist = f"ana-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    try:
        for provider, tag_key in (("lastfm", "rock"), ("listenbrainz", "jazz")):
            await e.x(
                "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, tags_next_due_at) "
                "VALUES (:p, :a, 'Ana', 1, now() + interval '7 days')",
                p=provider, a=artist,
            )
            await e.x(
                "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
                "VALUES (:p, :a, :k, :k, 50)",
                p=provider, a=artist, k=tag_key,
            )

        only_lastfm = (await store.artist_tags([artist], readable=("lastfm",)))[artist]
        both = (await store.artist_tags([artist], readable=("listenbrainz", "lastfm")))[artist]

        assert [(tag.tag_key, tag.provider) for tag in only_lastfm] == [("rock", "lastfm")]
        assert [(tag.tag_key, tag.provider) for tag in both] == [("rock", "lastfm"), ("jazz", "listenbrainz")]
        assert await store.artist_tags([artist], readable=()) == {}

        await e.x("UPDATE graph_artist SET tags_next_due_at = now() - interval '61 days' WHERE artist_key = :a", a=artist)
        stale = (await store.artist_tags([artist], readable=("listenbrainz", "lastfm")))[artist]
        assert [(tag.tag_key, tag.provider) for tag in stale] == [("rock", "lastfm")]  # sólo la de ListenBrainz caduca
    finally:
        await e.x("DELETE FROM graph_artist WHERE artist_key = :a", a=artist)


async def test_cache_state_ignores_listenbrainz_tag_rows(e: E) -> None:
    key = f"tag-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    insert = (
        "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, status, next_due_at) "
        "VALUES (:p, :k, 'Rock', 1, 'ok', :due)"
    )
    try:
        await e.x(insert, p="listenbrainz", k=key, due=DUE)
        assert await store.cache_state([key]) == {}

        await e.x(insert, p="lastfm", k=key, due=DUE)
        assert set(await store.cache_state([key])) == {key}
    finally:
        await e.x("DELETE FROM graph_tag WHERE tag_key = :k", k=key)


async def test_tag_top_tracks_of_listenbrainz_caducate_with_their_tag(e: E) -> None:
    key = f"tag-{e.tag}"
    artist = f"ana-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    readable = ("lastfm", "listenbrainz")
    try:
        for provider, title_key in (("lastfm", "uno"), ("listenbrainz", "dos")):
            await e.x(
                "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, status, next_due_at) "
                "VALUES (:p, :k, 'Rock', 1, 'ok', :due)",
                p=provider, k=key, due=DUE,
            )
            await e.x(
                "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
                "VALUES (:p, :k, :a, :t, 'Ana', :t, 1)",
                p=provider, k=key, a=artist, t=title_key,
            )

        fresh, _ = await store.tag_top_tracks([key], readable=readable)
        assert {t.provider for t in fresh[key]} == {"lastfm", "listenbrainz"}

        for due in (datetime.now(UTC) - timedelta(days=59), None):
            await e.x("UPDATE graph_tag SET next_due_at = :d WHERE provider = 'listenbrainz' AND tag_key = :k", d=due, k=key)
            tracks, names = await store.tag_top_tracks([key], readable=readable)
            expected = {"lastfm", "listenbrainz"} if due is not None else {"lastfm"}
            assert {t.provider for t in tracks[key]} == expected, due
            assert set(names) == ({(artist, "uno"), (artist, "dos")} if due is not None else {(artist, "uno")}), due

        await e.x(
            "UPDATE graph_tag SET next_due_at = now() - interval '61 days' WHERE provider = 'listenbrainz' AND tag_key = :k",
            k=key,
        )
        tracks, names = await store.tag_top_tracks([key], readable=readable)
        assert {t.provider for t in tracks[key]} == {"lastfm"}  # la de Last.fm se lee aunque venza
        assert set(names) == {(artist, "uno")}
    finally:
        await e.x("DELETE FROM graph_tag WHERE tag_key = :k", k=key)  # las filas caen en cascada


async def test_tag_top_tracks_only_come_from_the_readable_providers(e: E) -> None:
    key = f"tag-{e.tag}"
    artist = f"ana-{e.tag}"
    store = PostgresTagCacheStore(e.worker)
    try:
        for provider, title_key, rank in (("lastfm", "uno", 1), ("listenbrainz", "dos", 1)):
            await e.x(
                "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, status, next_due_at) "
                "VALUES (:p, :k, 'Rock', 1, 'ok', :due)",
                p=provider, k=key, due=DUE,
            )
            await e.x(
                "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
                "VALUES (:p, :k, :a, :t, 'Ana', :t, :r)",
                p=provider, k=key, a=artist, t=title_key, r=rank,
            )

        only_lastfm, names = await store.tag_top_tracks([key], readable=("lastfm",))
        both, both_names = await store.tag_top_tracks([key], readable=("lastfm", "listenbrainz"))

        assert [(t.title_key, t.provider) for t in only_lastfm[key]] == [("uno", "lastfm")]
        assert set(names) == {(artist, "uno")}
        assert [(t.title_key, t.provider) for t in both[key]] == [("uno", "lastfm"), ("dos", "listenbrainz")]
        assert set(both_names) == {(artist, "uno"), (artist, "dos")}
        assert await store.tag_top_tracks([key], readable=()) == ({}, {})
    finally:
        await e.x("DELETE FROM graph_tag WHERE tag_key = :k", k=key)  # las filas caen en cascada
