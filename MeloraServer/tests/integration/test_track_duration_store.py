"""`PostgresTrackDurationStore` contra PostgreSQL real (M23b S3c-1). Rol del worker; el propietario lee."""

from __future__ import annotations

from datetime import timedelta

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.track_duration_store import (
    DURATION_TTL_UNKNOWN,
    DURATION_TTL_WITH_VALUE,
    SOURCE_TAG_TOP_TRACKS,
    SOURCE_TRACK_GET_INFO,
    PostgresTrackDurationStore,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)


async def row(e: E, key: tuple[str, str]) -> dict | None:
    rows = await e.q(
        "SELECT * FROM lastfm_track_duration WHERE artist_key = :a AND title_key = :t", a=key[0], t=key[1]
    )
    return rows[0] if rows else None


async def clean(e: E, *keys: tuple[str, str]) -> None:
    for artist_key, title_key in keys:
        await e.x("DELETE FROM lastfm_track_duration WHERE artist_key = :a AND title_key = :t", a=artist_key, t=title_key)


async def test_track_info_ttl_with_value_and_without(e: E) -> None:
    known, unknown = (f"art-{e.tag}", "con"), (f"art-{e.tag}", "sin")
    store = PostgresTrackDurationStore(e.worker)
    try:
        await store.record_from_track_info(known, 215)
        await store.record_from_track_info(unknown, None)
        a, b = await row(e, known), await row(e, unknown)
        assert a["duration_s"] == 215 and a["source"] == SOURCE_TRACK_GET_INFO
        assert a["expires_at"] - a["checked_at"] == DURATION_TTL_WITH_VALUE == timedelta(days=30)
        assert b["duration_s"] is None
        assert b["expires_at"] - b["checked_at"] == DURATION_TTL_UNKNOWN == timedelta(days=7)
        assert a["normalizer_version"] == NORMALIZER_VERSION
    finally:
        await clean(e, known, unknown)


async def test_track_info_rewrites_an_expired_row(e: E) -> None:
    key = (f"art-{e.tag}", "caducada")
    store = PostgresTrackDurationStore(e.worker)
    try:
        await store.record_from_track_info(key, None)
        await e.x(
            "UPDATE lastfm_track_duration SET expires_at = now() - interval '1 day' "
            "WHERE artist_key = :a AND title_key = :t",
            a=key[0],
            t=key[1],
        )
        await store.record_from_track_info(key, 180)
        after = await row(e, key)
        assert after["duration_s"] == 180
        assert after["expires_at"] > after["checked_at"]
    finally:
        await clean(e, key)


async def test_tag_top_tracks_never_overwrites_a_current_row(e: E) -> None:
    key, fresh = (f"art-{e.tag}", "vigente"), (f"art-{e.tag}", "nueva")
    store = PostgresTrackDurationStore(e.worker)
    try:
        await store.record_from_track_info(key, 200)
        await store.record_from_tag_top_tracks([(key, 999), (fresh, 240)])
        kept, inserted = await row(e, key), await row(e, fresh)
        assert kept["duration_s"] == 200 and kept["source"] == SOURCE_TRACK_GET_INFO
        assert inserted["duration_s"] == 240 and inserted["source"] == SOURCE_TAG_TOP_TRACKS
        assert inserted["expires_at"] - inserted["checked_at"] == DURATION_TTL_WITH_VALUE
    finally:
        await clean(e, key, fresh)


async def test_tag_top_tracks_replaces_an_expired_row_and_keeps_the_current_one(e: E) -> None:
    expired, current = (f"art-{e.tag}", "vencida"), (f"art-{e.tag}", "vigente2")
    store = PostgresTrackDurationStore(e.worker)
    try:
        await store.record_from_track_info(expired, None)
        await store.record_from_track_info(current, 200)
        await e.x(
            "UPDATE lastfm_track_duration SET expires_at = now() - interval '1 day' "
            "WHERE artist_key = :a AND title_key = :t",
            a=expired[0],
            t=expired[1],
        )
        await store.record_from_tag_top_tracks([(expired, 321), (current, 999), (expired, 111)])
        replaced, kept = await row(e, expired), await row(e, current)
        assert replaced["duration_s"] == 321 and replaced["source"] == SOURCE_TAG_TOP_TRACKS
        assert replaced["expires_at"] - replaced["checked_at"] == DURATION_TTL_WITH_VALUE
        assert kept["duration_s"] == 200 and kept["source"] == SOURCE_TRACK_GET_INFO
    finally:
        await clean(e, expired, current)


async def test_tag_top_tracks_skips_missing_and_non_positive(e: E) -> None:
    zero, none_, ok = (f"art-{e.tag}", "cero"), (f"art-{e.tag}", "nada"), (f"art-{e.tag}", "ok")
    store = PostgresTrackDurationStore(e.worker)
    try:
        await store.record_from_tag_top_tracks([(zero, 0), (none_, None), (ok, 100)])
        assert await row(e, zero) is None and await row(e, none_) is None
        assert (await row(e, ok))["duration_s"] == 100
    finally:
        await clean(e, zero, none_, ok)


async def test_table_has_no_user_column(e: E) -> None:
    columns = await e.q(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'lastfm_track_duration'"
    )
    assert columns and not [c for c in columns if "user" in c["column_name"]]
