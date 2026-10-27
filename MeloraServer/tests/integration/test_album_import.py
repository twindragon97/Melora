"""T1 (D-257): `write_album_import` contra `melora_ci`, ejecutado como `melora_app`.

Sin red: el `AlbumDetail` se construye a mano. Lo que ejercita es el SQL real, los
SAVEPOINT y los privilegios de la migración 0040 (INSERT sin DELETE, UPDATE por columna).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_import import (
    PROVIDER,
    AlbumImportResult,
    plan_album_import,
    write_album_import,
)
from melora.providers.catalog import (
    MUSIC_VIDEO_TYPE,
    OFFICIAL_AUDIO_VIDEO_TYPE,
    AlbumDetail,
    ArtistRef,
    CandidateTrack,
)
from tests.integration.test_artwork_chain import _album, _artist, _track  # noqa: F401
from tests.integration.test_artwork_ingest import app_engine, owner_engine  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog  # noqa: F401  (autouse)

TIMEOUT_SECONDS = 30.0
_ARTIST = ArtistRef(name="Banda Prueba", provider_id="UC_banda_prueba")


def _atv(video_id: str, title: str, seconds: int = 200) -> CandidateTrack:
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=(_ARTIST,),
        duration_s=seconds,
        video_type=OFFICIAL_AUDIO_VIDEO_TYPE,
    )


def _omv(video_id: str, title: str, seconds: int = 180) -> CandidateTrack:
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=(_ARTIST,),
        duration_s=seconds,
        video_type=MUSIC_VIDEO_TYPE,
    )


def _album_detail(browse_id: str, *tracks: CandidateTrack, title: str = "Disco Uno") -> AlbumDetail:
    return AlbumDetail(browse_id=browse_id, title=title, artists=(_ARTIST,), year=2020, tracks=tracks)


async def _import(
    engine: AsyncEngine, album: AlbumDetail, artwork_id: uuid.UUID | None = None
) -> AlbumImportResult:
    plan = plan_album_import(album, audio_versions_resolved=True)
    async with asyncio.timeout(TIMEOUT_SECONDS):
        async with engine.begin() as connection:
            return await write_album_import(connection, plan, artwork_id=artwork_id)


async def _rows(engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with engine.connect() as connection:
        return list((await connection.execute(text(sql), params)).all())


async def _count(engine: AsyncEngine, table: str) -> int:
    return (await _rows(engine, f"SELECT count(*) FROM {table}"))[0][0]


async def _seed_artwork(owner_engine: AsyncEngine) -> uuid.UUID:  # noqa: F811
    artwork_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": artwork_id, "h": uuid.uuid4().hex * 2},
        )
    return artwork_id


async def _seed_track_with_recordings(
    owner_engine: AsyncEngine,  # noqa: F811
    video_ids: list[str],
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    artist_id = await _artist(owner_engine)
    track_id = await _track(owner_engine, artist_id, [], artwork_id)
    async with owner_engine.begin() as connection:
        for video_id in video_ids:
            await connection.execute(
                text(
                    "INSERT INTO track_recording (id, track_id, video_id, confidence, "
                    "resolution_id) VALUES (gen_random_uuid(), :t, :v, 'matched_manual', NULL)"
                ),
                {"t": track_id, "v": video_id},
            )
    return track_id


async def test_happy_path_writes_every_table(app_engine: AsyncEngine, owner_engine: AsyncEngine) -> None:  # noqa: F811
    album = _album_detail("MPREb_happy", _atv("atv-1", "Uno"), _omv("omv-2", "Dos"), _atv("atv-3", "Tres"))

    result = await _import(app_engine, album)

    assert result.created is True
    assert (result.tracks_created, result.tracks_reused) == (3, 0)
    (row,) = await _rows(
        owner_engine,
        "SELECT title, title_normalized, release_type, edition, release_year, total_tracks, "
        "normalizer_version FROM album WHERE id = :id",
        id=result.album_id,
    )
    assert row[0] == "Disco Uno"
    assert row[1] == "disco uno"
    assert (row[2], row[3], row[4], row[5]) == ("album", "standard", 2020, 3)
    assert row[6] >= 1
    assert await _rows(
        owner_engine,
        "SELECT provider, external_id, fetched_at IS NOT NULL FROM album_provider_ref WHERE album_id = :id",
        id=result.album_id,
    ) == [(PROVIDER, "MPREb_happy", True)]
    album_tracks = await _rows(
        owner_engine,
        "SELECT at.track_no, at.disc_no, at.provider_video_id, t.is_official_audio, t.title, "
        "t.duration_ms_canonical FROM album_track at JOIN track t ON t.id = at.track_id "
        "WHERE at.album_id = :id ORDER BY at.track_no",
        id=result.album_id,
    )
    assert album_tracks == [
        (1, 1, "atv-1", True, "Uno", 200_000),
        (2, 1, "omv-2", False, "Dos", 180_000),
        (3, 1, "atv-3", True, "Tres", 200_000),
    ]
    assert await _count(owner_engine, "track") == 3
    assert await _count(owner_engine, "track_artist") == 3
    recordings = await _rows(
        owner_engine, "SELECT video_id, confidence FROM track_recording ORDER BY video_id"
    )
    assert recordings == [("atv-1", "matched_manual"), ("atv-3", "matched_manual")]


async def test_existing_atv_track_is_reused_and_not_rewritten(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    artwork = await _seed_artwork(owner_engine)
    unfilled = await _seed_track_with_recordings(owner_engine, ["atv-null"])
    already = await _seed_artwork(owner_engine)
    filled = await _seed_track_with_recordings(owner_engine, ["atv-filled"], already)
    album = _album_detail("MPREb_reuse", _atv("atv-null", "Otro Titulo", 111), _atv("atv-filled", "Y Otro", 99))

    result = await _import(app_engine, album, artwork)

    assert (result.created, result.tracks_created, result.tracks_reused) == (True, 0, 2)
    rows = {
        row[0]: row
        for row in await _rows(
            owner_engine, "SELECT id, title, duration_ms_canonical, artwork_id FROM track"
        )
    }
    assert rows[unfilled][1:] == ("Pista", 200_000, artwork)
    assert rows[filled][1:] == ("Pista", 200_000, already)
    assert await _count(owner_engine, "track") == 2
    assert await _count(owner_engine, "album_track") == 2


async def test_new_atv_track_shared_between_two_albums(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    first = await _import(app_engine, _album_detail("MPREb_a", _atv("shared", "Compartida"), title="A"))
    second = await _import(app_engine, _album_detail("MPREb_b", _atv("shared", "Compartida"), title="B"))

    assert (first.tracks_created, first.tracks_reused) == (1, 0)
    assert (second.created, second.tracks_created, second.tracks_reused) == (True, 0, 1)
    assert await _count(owner_engine, "track") == 1
    assert await _count(owner_engine, "album_track") == 2
    assert await _count(owner_engine, "track_recording") == 1


async def test_two_video_ids_on_one_track_write_one_row(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    # Un solo `track_recording` por pista (índice único): dos video_id sobre la misma pista
    # sólo ocurren cuando una pista se fusionó en otra (`merged_into_id`).
    survivor = await _seed_track_with_recordings(owner_engine, ["dup-1"])
    merged = await _seed_track_with_recordings(owner_engine, ["dup-2"])
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :s WHERE id = :m"), {"s": survivor, "m": merged}
        )
    album = _album_detail("MPREb_dup", _atv("dup-1", "Una"), _atv("dup-2", "Una otra vez"), _atv("new-3", "Tres"))

    result = await _import(app_engine, album)

    assert (result.tracks_created, result.tracks_reused) == (1, 1)
    rows = await _rows(
        owner_engine,
        "SELECT track_no, provider_video_id FROM album_track WHERE album_id = :id ORDER BY track_no",
        id=result.album_id,
    )
    assert rows == [(1, "dup-1"), (3, "new-3")]
    (total,) = (await _rows(owner_engine, "SELECT total_tracks FROM album WHERE id = :id", id=result.album_id))[0]
    assert total == 2


async def test_lost_album_race_returns_winner_and_leaves_no_orphans(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    artist_id = await _artist(owner_engine)
    winner = await _album(owner_engine, artist_id)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO album_provider_ref (provider, external_id, album_id) VALUES (:p, :e, :a)"),
            {"p": PROVIDER, "e": "MPREb_race", "a": winner},
        )
    albums_before = await _count(owner_engine, "album")
    tracks_before = await _count(owner_engine, "track")

    result = await _import(app_engine, _album_detail("MPREb_race", _atv("race-1", "Uno")))

    assert result == AlbumImportResult(album_id=winner, created=False, tracks_created=0, tracks_reused=0)
    assert await _count(owner_engine, "album") == albums_before
    assert await _count(owner_engine, "track") == tracks_before
    assert await _count(owner_engine, "album_track") == 0
    assert await _count(owner_engine, "track_recording") == 0
    assert await _count(owner_engine, "album_provider_ref") == 1


async def test_concurrent_imports_of_same_browse_id_yield_one_album(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    album = _album_detail("MPREb_conc", _atv("c-1", "Uno"), _atv("c-2", "Dos"))

    results = await asyncio.gather(_import(app_engine, album), _import(app_engine, album))

    assert sorted(result.created for result in results) == [False, True]
    assert results[0].album_id == results[1].album_id
    assert await _count(owner_engine, "album") == 1
    assert await _count(owner_engine, "album_track") == 2
    assert await _count(owner_engine, "track") == 2
