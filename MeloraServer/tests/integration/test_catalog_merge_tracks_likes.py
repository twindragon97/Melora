"""M24d I1b-2: pasos 9d, 9e y 9f de `catalog_merge_tracks` (privadas que chocan por PK) contra `melora_ci`."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_private import (  # noqa: F401
    _journal,
    _loved,
    _playlist_item,
    _resolution,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_user_deletion import _insert_user

_NOW = datetime.now(timezone.utc).replace(microsecond=0)
_OLD = _NOW - timedelta(days=10)
_OLDER = _NOW - timedelta(days=20)
_LOVE_SENT_COLUMNS = {"user_id", "track_id", "artist", "track", "sent_at"}
_LOVE_QUEUE_COLUMNS = {
    "user_id",
    "track_id",
    "action",
    "artist",
    "track",
    "state",
    "attempts",
    "next_attempt_at",
    "claimed_at",
    "version",
    "created_at",
}


@pytest.fixture
async def users(test_db_env: Settings, actor):
    """Tres usuarios propios; limpia lo sembrado antes de que `actor` borre las pistas."""
    u1, _ = await _insert_user(test_db_env)
    u2, _ = await _insert_user(test_db_env)
    u3, _ = await _insert_user(test_db_env)
    yield u1, u2, u3
    ids = {"u1": u1, "u2": u2, "u3": u3}
    for table in ("track_like", "lastfm_love_sent", "lastfm_love_queue", "lastfm_loved_item"):
        await _owner(test_db_env, f"DELETE FROM {table} WHERE user_id IN (:u1, :u2, :u3)", ids)
    await _owner(test_db_env, "DELETE FROM match_resolution WHERE target_title = 'm24d-i1b1'", {})
    await _owner(
        test_db_env,
        "DELETE FROM playlist_item WHERE playlist_id IN (SELECT id FROM playlist WHERE user_id IN (:u1, :u2, :u3))",
        ids,
    )
    await _owner(test_db_env, "DELETE FROM playlist WHERE user_id IN (:u1, :u2, :u3)", ids)
    await _owner(test_db_env, "DELETE FROM app_user WHERE id IN (:u1, :u2, :u3)", ids)


async def _like(settings: Settings, user: uuid.UUID, track: uuid.UUID, liked_at: datetime) -> None:
    await _owner(
        settings,
        "INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, :at)",
        {"u": user, "t": track, "at": liked_at},
    )


async def _sent(settings: Settings, user: uuid.UUID, track: uuid.UUID) -> None:
    await _owner(
        settings,
        "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) VALUES (:u, :t, 'Ar', 'Ti', :at)",
        {"u": user, "t": track, "at": _NOW},
    )


async def _queue(
    settings: Settings,
    user: uuid.UUID,
    track: uuid.UUID,
    *,
    state: str = "pending",
    attempts: int = 0,
    version: int = 1,
    claimed_at: datetime | None = None,
) -> None:
    await _owner(
        settings,
        "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, state, attempts, "
        "next_attempt_at, claimed_at, version, created_at) "
        "VALUES (:u, :t, 'love', 'Ar', 'Ti', :state, :attempts, :now, :claimed, :version, :now)",
        {
            "u": user,
            "t": track,
            "state": state,
            "attempts": attempts,
            "now": _NOW,
            "claimed": claimed_at,
            "version": version,
        },
    )


async def test_like_deleted_rows_have_the_highest_seq_so_the_undo_runs_them_first(
    test_db_env: Settings, actor, users
) -> None:
    # El undo recorre seq descendente: `deleted` debe ir antes que `inserted`/`updated`, porque estos borran o
    # cambian la fila de B de la que depende reponer la de A.
    u1, u2, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)  # B no tenia like: inserted
    await _like(test_db_env, u2, a, _OLDER)  # A mas antiguo: updated
    await _like(test_db_env, u2, b, _OLD)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env,
        "SELECT action, seq FROM catalog_merge_moved_row WHERE merge_id = :m AND table_name = 'track_like'",
        {"m": merge_id},
    )
    deleted = [seq for action, seq in rows if action == "deleted"]
    others = [seq for action, seq in rows if action != "deleted"]
    assert len(deleted) == 2 and len(others) == 2
    assert min(deleted) > max(others)


async def test_like_least_three_outcomes_in_one_merge(test_db_env: Settings, actor, users) -> None:
    u1, u2, u3 = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)  # solo en A
    await _like(test_db_env, u2, a, _OLDER)  # A mas antiguo que B
    await _like(test_db_env, u2, b, _OLD)
    await _like(test_db_env, u3, a, _OLD)  # B mas antiguo que A
    await _like(test_db_env, u3, b, _OLDER)

    merge_id = await _merge(test_db_env, actor, a, b)

    finals = {
        row[0]: row[1]
        for row in await _owner_rows(
            test_db_env, "SELECT user_id, liked_at FROM track_like WHERE track_id = :b", {"b": b}
        )
    }
    assert finals == {u1: _OLD, u2: _OLDER, u3: _OLDER}
    left = await _owner_rows(test_db_env, "SELECT 1 FROM track_like WHERE track_id = :a", {"a": a})
    assert left == []
    journal = {(row[0], row[3]): (row[1], row[2]) for row in await _journal(test_db_env, merge_id, "track_like")}
    assert set(journal) == {
        (u1, "deleted"),
        (u1, "inserted"),
        (u2, "deleted"),
        (u2, "updated"),
        (u3, "deleted"),
    }
    assert journal[(u1, "deleted")][0] == {"user_id": str(u1), "track_id": str(a)}
    assert journal[(u1, "inserted")] == ({"user_id": str(u1), "track_id": str(b)}, None)
    assert journal[(u2, "updated")][0] == {"user_id": str(u2), "track_id": str(b)}
    assert datetime.fromisoformat(journal[(u2, "updated")][1]["liked_at"]) == _OLD
    assert datetime.fromisoformat(journal[(u2, "deleted")][1]["liked_at"]) == _OLDER
    assert datetime.fromisoformat(journal[(u3, "deleted")][1]["liked_at"]) == _OLD


async def test_claimed_love_queue_row_keeps_its_state_when_moved(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    claimed = _NOW - timedelta(minutes=3)
    await _queue(test_db_env, u1, a, state="sending", attempts=3, version=7, claimed_at=claimed)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env,
        "SELECT track_id, state, claimed_at, attempts, version FROM lastfm_love_queue WHERE user_id = :u",
        {"u": u1},
    )
    assert [tuple(row) for row in rows] == [(b, "sending", claimed, 3, 7)]
    assert await _journal(test_db_env, merge_id, "lastfm_love_queue") == [
        (u1, {"user_id": str(u1), "track_id": str(b)}, {"track_id": str(a)}, "updated")
    ]


async def test_colliding_love_sent_is_deleted_with_the_whole_row(test_db_env: Settings, actor, users) -> None:
    u1, u2, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _sent(test_db_env, u1, a)
    await _sent(test_db_env, u1, b)
    await _sent(test_db_env, u2, a)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env,
        "SELECT user_id, track_id FROM lastfm_love_sent WHERE user_id IN (:u1, :u2)",
        {"u1": u1, "u2": u2},
    )
    assert {tuple(row) for row in rows} == {(u1, b), (u2, b)}
    journal = await _journal(test_db_env, merge_id, "lastfm_love_sent")
    by_action = {row[3]: row for row in journal}
    assert len(journal) == 2
    assert by_action["deleted"][0] == u1
    assert by_action["deleted"][1] == {"user_id": str(u1), "track_id": str(a)}
    assert set(by_action["deleted"][2]) == _LOVE_SENT_COLUMNS
    assert by_action["deleted"][2]["track_id"] == str(a)
    assert tuple(by_action["updated"][:3]) == (u2, {"user_id": str(u2), "track_id": str(b)}, {"track_id": str(a)})


async def test_colliding_love_queue_is_deleted_with_the_whole_row(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _queue(test_db_env, u1, a, attempts=2, version=4)
    await _queue(test_db_env, u1, b, attempts=5, version=9)

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env, "SELECT track_id, attempts, version FROM lastfm_love_queue WHERE user_id = :u", {"u": u1}
    )
    assert [tuple(row) for row in rows] == [(b, 5, 9)]
    journal = await _journal(test_db_env, merge_id, "lastfm_love_queue")
    assert len(journal) == 1
    user_id, row_key, before, action = journal[0]
    assert (user_id, action) == (u1, "deleted")
    assert row_key == {"user_id": str(u1), "track_id": str(a)}
    assert set(before) == _LOVE_QUEUE_COLUMNS
    assert (before["attempts"], before["version"], before["state"], before["track_id"]) == (2, 4, "pending", str(a))


async def test_seq_is_consecutive_across_the_six_tables(test_db_env: Settings, actor, users) -> None:
    u1, u2, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _playlist_item(test_db_env, u1, a)  # 1 fila
    await _loved(test_db_env, u1, a, "x")  # 1 fila
    await _resolution(test_db_env, a, u2)  # 1 fila
    await _like(test_db_env, u1, a, _OLD)  # deleted + inserted = 2 filas
    await _sent(test_db_env, u1, a)  # 1 fila
    await _queue(test_db_env, u1, a)  # 1 fila

    merge_id = await _merge(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env,
        "SELECT seq, table_name FROM catalog_merge_moved_row WHERE merge_id = :m ORDER BY seq",
        {"m": merge_id},
    )
    assert [row[0] for row in rows] == [1, 2, 3, 4, 5, 6, 7]
    assert {row[1] for row in rows} == {
        "playlist_item",
        "lastfm_loved_item",
        "match_resolution",
        "track_like",
        "lastfm_love_sent",
        "lastfm_love_queue",
    }
