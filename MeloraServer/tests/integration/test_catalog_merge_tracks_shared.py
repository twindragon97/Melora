"""M24d I1c-1: pasos 10a y 10b de `catalog_merge_tracks` (tablas compartidas) contra `melora_ci`.

Importa los helpers del esqueleto en vez de copiarlos. `actor` se importa tambien para que pytest resuelva el
fixture en este modulo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _MARK,
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)

_NOW = datetime.now(timezone.utc)
_ALBUM_MARK = "m24d-i1c1"
_MIX_PREFIX = "m24d-i1c1"


@pytest.fixture
async def shared(test_db_env: Settings, actor):
    """Limpia albumes y candidatos sembrados antes de que `actor` borre pistas y artista."""
    yield
    await _owner(test_db_env, f"DELETE FROM mix_candidate_resolution WHERE artist_key LIKE '{_MIX_PREFIX}%'", {})
    await _owner(
        test_db_env,
        f"DELETE FROM album_track WHERE album_id IN (SELECT id FROM album WHERE title = '{_ALBUM_MARK}')",
        {},
    )
    await _owner(test_db_env, f"DELETE FROM album WHERE title = '{_ALBUM_MARK}'", {})


async def _album(settings: Settings) -> uuid.UUID:
    artist = (await _owner_rows(settings, f"SELECT id FROM artist WHERE name = '{_MARK}'"))[0][0]
    album_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_type, edition, "
        f"normalizer_version, created_at) VALUES (:id, '{_ALBUM_MARK}', :normalized, :artist, 'album', "
        "'standard', 1, :now)",
        {"id": album_id, "normalized": f"{_ALBUM_MARK}-{album_id}", "artist": artist, "now": _NOW},
    )
    return album_id


async def _album_track(
    settings: Settings, album_id: uuid.UUID, track_id: uuid.UUID, disc_no: int, track_no: int
) -> None:
    await _owner(
        settings,
        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) VALUES (:a, :t, :d, :n)",
        {"a": album_id, "t": track_id, "d": disc_no, "n": track_no},
    )


async def _positions(settings: Settings, album_id: uuid.UUID) -> set[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT track_id, disc_no, track_no FROM album_track WHERE album_id = :a",
        {"a": album_id},
    )
    return {tuple(row) for row in rows}


async def _journal(settings: Settings, merge_id: uuid.UUID, table: str) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT user_id, row_key, before, action FROM catalog_merge_moved_row "
        "WHERE merge_id = :m AND table_name = :t ORDER BY seq",
        {"m": merge_id, "t": table},
    )
    return [tuple(row) for row in rows]


async def test_album_track_collision_is_deleted_and_the_rest_moves_in_one_merge(
    test_db_env: Settings, actor, shared
) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    album1, album2, album3 = [await _album(test_db_env) for _ in range(3)]
    await _album_track(test_db_env, album1, a, 1, 3)
    await _album_track(test_db_env, album1, b, 2, 7)
    await _album_track(test_db_env, album2, a, 1, 5)
    await _album_track(test_db_env, album3, c, 1, 1)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _positions(test_db_env, album1) == {(b, 2, 7)}
    assert await _positions(test_db_env, album2) == {(b, 1, 5)}
    assert await _positions(test_db_env, album3) == {(c, 1, 1)}
    journal = await _journal(test_db_env, merge_id, "album_track")
    assert journal == [
        (
            None,
            {"album_id": str(album1), "track_id": str(a)},
            {
                "album_id": str(album1),
                "track_id": str(a),
                "disc_no": 1,
                "track_no": 3,
                "upstream_missing_since": None,
                "provider_video_id": None,
            },
            "deleted",
        ),
        (None, {"album_id": str(album2), "track_id": str(b)}, {"track_id": str(a)}, "updated"),
    ]


async def test_album_track_move_does_not_clash_with_the_position_unique(
    test_db_env: Settings, actor, shared
) -> None:
    a, b, other = [await _track(test_db_env) for _ in range(3)]
    album = await _album(test_db_env)
    await _album_track(test_db_env, album, a, 1, 1)
    await _album_track(test_db_env, album, other, 1, 2)

    await _merge(test_db_env, actor, a, b)

    assert await _positions(test_db_env, album) == {(b, 1, 1), (other, 1, 2)}


async def _mix(settings: Settings, key: str, outcome: str, track_id: uuid.UUID | None) -> None:
    await _owner(
        settings,
        "INSERT INTO mix_candidate_resolution (artist_key, title_key, normalizer_version, outcome, track_id, "
        "checked_at) VALUES (:ak, :tk, 1, :outcome, :track, :now)",
        {"ak": f"{_MIX_PREFIX}-{key}", "tk": f"t-{key}", "outcome": outcome, "track": track_id, "now": _NOW},
    )


async def _mix_row(settings: Settings, key: str) -> tuple:
    rows = await _owner_rows(
        settings,
        "SELECT outcome, track_id FROM mix_candidate_resolution WHERE artist_key = :ak",
        {"ak": f"{_MIX_PREFIX}-{key}"},
    )
    return tuple(rows[0])


async def test_mix_candidate_resolution_moves_only_the_absorbed_ones_and_keeps_outcome(
    test_db_env: Settings, actor, shared
) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    await _mix(test_db_env, "a", "resolved", a)
    await _mix(test_db_env, "c", "resolved", c)
    await _mix(test_db_env, "none", "no_match", None)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _mix_row(test_db_env, "a") == ("resolved", b)
    assert await _mix_row(test_db_env, "c") == ("resolved", c)
    assert await _mix_row(test_db_env, "none") == ("no_match", None)
    assert await _journal(test_db_env, merge_id, "mix_candidate_resolution") == [
        (
            None,
            {"artist_key": f"{_MIX_PREFIX}-a", "title_key": "t-a"},
            {"track_id": str(a)},
            "updated",
        )
    ]
