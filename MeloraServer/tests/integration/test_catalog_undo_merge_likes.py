"""M24d I2b-1: el undo de `track_like` (rama de `catalog_undo_merge`, 0072) contra `melora_ci`, las tres formas.

Pistas sin caratula, listas, audio ni nada privado mas: el diario solo lleva filas de `track_like`.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_likes import (  # noqa: F401  (users es una fixture)
    _NOW,
    _OLD,
    _OLDER,
    _like,
    users,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es una fixture)
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo


async def _liked_at(settings: Settings, user: uuid.UUID, track: uuid.UUID) -> datetime | None:
    rows = await _owner_rows(
        settings, "SELECT liked_at FROM track_like WHERE user_id = :u AND track_id = :t", {"u": user, "t": track}
    )
    return rows[0][0] if rows else None


async def _assert_undone_with_empty_journal(settings: Settings, merge_id: uuid.UUID) -> None:
    undone = await _owner_rows(settings, "SELECT undone_at FROM catalog_merge WHERE id = :id", {"id": merge_id})
    assert undone[0][0] is not None
    journal = await _owner_rows(
        settings, "SELECT count(*) FROM catalog_merge_moved_row WHERE merge_id = :id", {"id": merge_id}
    )
    assert journal[0][0] == 0


async def test_inserted_like_round_trips_exactly(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)

    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _liked_at(test_db_env, u1, b) == _OLD
    assert await _liked_at(test_db_env, u1, a) is None

    await _undo(test_db_env, actor, merge_id)

    # Las dos pistas en una sola comparacion: si el like de A se pierde, el fallo muestra tambien a B.
    assert (await _liked_at(test_db_env, u1, a), await _liked_at(test_db_env, u1, b)) == (_OLD, None)
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_updated_like_gives_b_its_previous_date_back(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLDER)
    await _like(test_db_env, u1, b, _OLD)

    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _liked_at(test_db_env, u1, b) == _OLDER

    await _undo(test_db_env, actor, merge_id)

    assert await _liked_at(test_db_env, u1, a) == _OLDER
    assert await _liked_at(test_db_env, u1, b) == _OLD
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_like_where_least_changed_nothing_only_restores_a(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)
    await _like(test_db_env, u1, b, _OLDER)

    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _liked_at(test_db_env, u1, b) == _OLDER
    actions = await _owner_rows(
        test_db_env,
        "SELECT action FROM catalog_merge_moved_row WHERE merge_id = :m AND table_name = 'track_like'",
        {"m": merge_id},
    )
    assert [row[0] for row in actions] == ["deleted"]

    await _undo(test_db_env, actor, merge_id)

    assert await _liked_at(test_db_env, u1, a) == _OLD
    assert await _liked_at(test_db_env, u1, b) == _OLDER
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_like_redone_on_b_stays_on_b(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE track_like SET liked_at = :at WHERE user_id = :u AND track_id = :t",
        {"at": _NOW, "u": u1, "t": b},
    )

    await _undo(test_db_env, actor, merge_id)

    assert await _liked_at(test_db_env, u1, b) == _NOW
    assert await _liked_at(test_db_env, u1, a) is None
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_like_removed_from_b_does_not_come_back_on_a(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "DELETE FROM track_like WHERE user_id = :u AND track_id = :t", {"u": u1, "t": b})

    await _undo(test_db_env, actor, merge_id)

    assert await _liked_at(test_db_env, u1, a) is None
    assert await _liked_at(test_db_env, u1, b) is None
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_three_users_each_follow_their_own_branch(test_db_env: Settings, actor, users) -> None:
    u1, u2, u3 = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLD)  # inserted
    await _like(test_db_env, u2, a, _OLDER)  # updated
    await _like(test_db_env, u2, b, _OLD)
    await _like(test_db_env, u3, a, _OLD)  # LEAST sin cambio
    await _like(test_db_env, u3, b, _OLDER)

    merge_id = await _merge(test_db_env, actor, a, b)
    await _undo(test_db_env, actor, merge_id)

    assert await _liked_at(test_db_env, u1, a) == _OLD
    assert await _liked_at(test_db_env, u1, b) is None
    assert await _liked_at(test_db_env, u2, a) == _OLDER
    assert await _liked_at(test_db_env, u2, b) == _OLD
    assert await _liked_at(test_db_env, u3, a) == _OLD
    assert await _liked_at(test_db_env, u3, b) == _OLDER
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_updated_like_redone_on_b_stays_on_b(test_db_env: Settings, actor, users) -> None:
    u1, _, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _like(test_db_env, u1, a, _OLDER)
    await _like(test_db_env, u1, b, _OLD)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE track_like SET liked_at = :at WHERE user_id = :u AND track_id = :t",
        {"at": _NOW, "u": u1, "t": b},
    )

    await _undo(test_db_env, actor, merge_id)

    assert (await _liked_at(test_db_env, u1, a), await _liked_at(test_db_env, u1, b)) == (None, _NOW)
    await _assert_undone_with_empty_journal(test_db_env, merge_id)


async def test_like_with_microseconds_round_trips(test_db_env: Settings, actor, users) -> None:
    u1, u2, _ = users
    a, b = [await _track(test_db_env) for _ in range(2)]
    precise = _OLD.replace(microsecond=123456)
    precise_older = _OLDER.replace(microsecond=654321)
    await _like(test_db_env, u1, a, precise)  # inserted
    await _like(test_db_env, u2, a, precise_older)  # updated
    await _like(test_db_env, u2, b, _OLD)

    merge_id = await _merge(test_db_env, actor, a, b)
    await _undo(test_db_env, actor, merge_id)

    assert (await _liked_at(test_db_env, u1, a), await _liked_at(test_db_env, u1, b)) == (precise, None)
    assert (await _liked_at(test_db_env, u2, a), await _liked_at(test_db_env, u2, b)) == (precise_older, _OLD)
    await _assert_undone_with_empty_journal(test_db_env, merge_id)
