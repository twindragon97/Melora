"""M24d I1b-1: pasos 9a, 9b y 9c de `catalog_merge_tracks` (tablas privadas sin colision) contra `melora_ci`.

Importa los helpers del esqueleto (`actor`, `_merge`, `_track`, ...) en vez de copiarlos: son los mismos y una
copia divergiria. `actor` se importa tambien para que pytest resuelva el fixture en este modulo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_user_deletion import _insert_user

_NOW = datetime.now(timezone.utc)
_MR_MARK = "m24d-i1b1"


@pytest.fixture
async def users(test_db_env: Settings, actor):
    """Dos usuarios propios; limpia lo privado sembrado antes de que `actor` borre las pistas."""
    u1, _ = await _insert_user(test_db_env)
    u2, _ = await _insert_user(test_db_env)
    yield u1, u2
    ids = {"u1": u1, "u2": u2}
    await _owner(test_db_env, f"DELETE FROM match_resolution WHERE target_title = '{_MR_MARK}'", {})
    await _owner(
        test_db_env,
        "DELETE FROM playlist_item WHERE playlist_id IN (SELECT id FROM playlist WHERE user_id IN (:u1, :u2))",
        ids,
    )
    await _owner(test_db_env, "DELETE FROM playlist WHERE user_id IN (:u1, :u2)", ids)
    await _owner(test_db_env, "DELETE FROM lastfm_loved_item WHERE user_id IN (:u1, :u2)", ids)
    await _owner(test_db_env, "DELETE FROM app_user WHERE id IN (:u1, :u2)", ids)


async def _playlist_item(settings: Settings, user_id: uuid.UUID, track_id: uuid.UUID) -> uuid.UUID:
    playlist_id, item_id = uuid.uuid4(), uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO playlist (id, user_id, name) VALUES (:id, :user_id, 'P')",
        {"id": playlist_id, "user_id": user_id},
    )
    await _owner(
        settings,
        "INSERT INTO playlist_item (id, playlist_id, track_id, position) VALUES (:id, :pl, :track, 0)",
        {"id": item_id, "pl": playlist_id, "track": track_id},
    )
    return item_id


async def _loved(settings: Settings, user_id: uuid.UUID, track_id: uuid.UUID, key: str = "k") -> None:
    await _owner(
        settings,
        "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
        "resolution_class, resolution_state, transient_failures, first_seen_at, updated_at, track_id) "
        "VALUES (:u, :ak, :tk, 'A', 'T', 1, 'loved_incremental', 'resolved', 0, :now, :now, :track)",
        {"u": user_id, "ak": f"a-{key}", "tk": f"t-{key}", "now": _NOW, "track": track_id},
    )


async def _resolution(
    settings: Settings, track_id: uuid.UUID, owner: uuid.UUID | None, state: str = "needs_choice"
) -> uuid.UUID:
    resolution_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO match_resolution (id, track_id, requested_by_user_id, target_title, target_artists, "
        f"request_kind, state, created_at, updated_at) VALUES (:id, :track, :owner, '{_MR_MARK}', "
        "CAST('[]' AS jsonb), 'user_play', :state, :now, :now)",
        {"id": resolution_id, "track": track_id, "owner": owner, "state": state, "now": _NOW},
    )
    return resolution_id


async def _resolution_row(settings: Settings, resolution_id: uuid.UUID) -> tuple:
    rows = await _owner_rows(
        settings, "SELECT track_id, state FROM match_resolution WHERE id = :id", {"id": resolution_id}
    )
    return tuple(rows[0])


async def _journal(settings: Settings, merge_id: uuid.UUID, table: str) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT user_id, row_key, before, action FROM catalog_merge_moved_row "
        "WHERE merge_id = :m AND table_name = :t ORDER BY seq",
        {"m": merge_id, "t": table},
    )
    return [tuple(row) for row in rows]


async def test_ownerless_needs_choice_is_left_alone_and_merge_succeeds(
    test_db_env: Settings, actor, users
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    orphan = await _resolution(test_db_env, a, None)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _resolution_row(test_db_env, orphan) == (a, "needs_choice")
    assert await _journal(test_db_env, merge_id, "match_resolution") == []


async def test_match_resolution_collision_is_dismissed_and_the_rest_moves(
    test_db_env: Settings, actor, users
) -> None:
    u1, u2 = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    u1_on_a = await _resolution(test_db_env, a, u1)
    u1_on_b = await _resolution(test_db_env, b, u1)
    u2_on_a = await _resolution(test_db_env, a, u2)
    queued = await _resolution(test_db_env, a, u1, "queued")
    transient = await _resolution(test_db_env, a, u2, "transient_failure")

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _resolution_row(test_db_env, u1_on_a) == (a, "dismissed")
    assert await _resolution_row(test_db_env, u1_on_b) == (b, "needs_choice")
    assert await _resolution_row(test_db_env, u2_on_a) == (b, "needs_choice")
    assert await _resolution_row(test_db_env, queued) == (a, "queued")
    assert await _resolution_row(test_db_env, transient) == (a, "transient_failure")
    journal = {
        (row[0], row[1]["id"]): (row[2], row[3]) for row in await _journal(test_db_env, merge_id, "match_resolution")
    }
    assert journal == {
        (u1, str(u1_on_a)): ({"state": "needs_choice"}, "updated"),
        (u2, str(u2_on_a)): ({"track_id": str(a)}, "updated"),
    }


async def test_playlist_item_moves_with_the_playlist_owner_in_the_journal(
    test_db_env: Settings, actor, users
) -> None:
    u1, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    item_id = await _playlist_item(test_db_env, u1, a)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(test_db_env, "SELECT track_id FROM playlist_item WHERE id = :id", {"id": item_id})
    assert rows[0][0] == b
    assert await _journal(test_db_env, merge_id, "playlist_item") == [
        (u1, {"id": str(item_id)}, {"track_id": str(a)}, "updated")
    ]


async def test_lastfm_loved_item_moves_with_its_full_key_in_the_journal(
    test_db_env: Settings, actor, users
) -> None:
    u1, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _loved(test_db_env, u1, a)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(test_db_env, "SELECT track_id FROM lastfm_loved_item WHERE user_id = :u", {"u": u1})
    assert rows[0][0] == b
    assert await _journal(test_db_env, merge_id, "lastfm_loved_item") == [
        (u1, {"user_id": str(u1), "artist_key": "a-k", "title_key": "t-k"}, {"track_id": str(a)}, "updated")
    ]


async def test_seq_is_unique_and_consecutive_across_the_three_tables(
    test_db_env: Settings, actor, users
) -> None:
    u1, u2 = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _playlist_item(test_db_env, u1, a)
    await _playlist_item(test_db_env, u2, a)
    await _loved(test_db_env, u1, a, "x")
    await _loved(test_db_env, u2, a, "y")
    await _resolution(test_db_env, a, u1)  # choca con la de B: se descarta (1 fila)
    await _resolution(test_db_env, b, u1)
    await _resolution(test_db_env, a, u2)  # se mueve (1 fila)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env,
        "SELECT seq, table_name FROM catalog_merge_moved_row WHERE merge_id = :m ORDER BY seq",
        {"m": merge_id},
    )
    assert [row[0] for row in rows] == [1, 2, 3, 4, 5, 6]
    assert [row[1] for row in rows] == ["playlist_item"] * 2 + ["lastfm_loved_item"] * 2 + ["match_resolution"] * 2
