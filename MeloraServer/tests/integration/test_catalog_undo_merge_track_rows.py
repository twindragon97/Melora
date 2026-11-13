"""M24d I2a-2: bloqueo `later_merge`, red de seguridad de estado y reposicion de la rama `track` de
`public.catalog_undo_merge` (0072). Pistas sin likes, listas ni audio: las demas tablas son S3a-2 y S3b."""

from __future__ import annotations

import uuid

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es una fixture)
    _artwork_of,
    _assert_fails,
    _merge,
    _merged_into,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo


async def _undone_at(settings: Settings, merge_id: uuid.UUID):
    return (await _owner_rows(settings, "SELECT undone_at FROM catalog_merge WHERE id = :id", {"id": merge_id}))[0][0]


async def _journal_rows(settings: Settings, merge_id: uuid.UUID) -> int:
    rows = await _owner_rows(
        settings, "SELECT count(*) FROM catalog_merge_moved_row WHERE merge_id = :id", {"id": merge_id}
    )
    return rows[0][0]


async def _new_artwork(settings: Settings) -> uuid.UUID:
    artwork_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO artwork (id, kind, state, content_hash) VALUES (:id, 'cover', 'available', :h)",
        {"id": artwork_id, "h": uuid.uuid4().hex * 2},
    )
    return artwork_id


async def _chain(settings: Settings, actor):
    """A->B y luego B->C: A queda comprimido hacia C."""
    a, b, c = [await _track(settings) for _ in range(3)]
    first = await _merge(settings, actor, a, b)
    second = await _merge(settings, actor, b, c)
    return a, b, c, first, second


async def test_undoing_a_merge_whose_survivor_was_absorbed_later_is_blocked(test_db_env: Settings, actor) -> None:
    a, _, c, first, second = await _chain(test_db_env, actor)
    assert await _merged_into(test_db_env, a) == c
    # La fila de compresion de A cuelga del diario del segundo merge, no del primero (que no mueve nada).
    assert await _journal_rows(test_db_env, first) == 0
    second_journal = await _journal_rows(test_db_env, second)
    assert second_journal > 0

    await _assert_fails("P0M01", _undo(test_db_env, actor, first))

    assert await _merged_into(test_db_env, a) == c
    assert await _undone_at(test_db_env, first) is None
    assert await _undone_at(test_db_env, second) is None
    assert await _journal_rows(test_db_env, second) == second_journal


async def test_undoing_the_last_merge_of_a_chain_restores_the_compression_and_unblocks(
    test_db_env: Settings, actor
) -> None:
    a, b, c, first, second = await _chain(test_db_env, actor)

    await _undo(test_db_env, actor, second)

    assert await _merged_into(test_db_env, b) is None
    assert await _merged_into(test_db_env, a) == b
    assert await _undone_at(test_db_env, second) is not None
    assert await _journal_rows(test_db_env, second) == 0

    await _undo(test_db_env, actor, first)
    assert await _merged_into(test_db_env, a) is None
    assert await _merged_into(test_db_env, c) is None


async def test_a_later_merge_into_the_same_survivor_blocks_only_the_earlier_one(
    test_db_env: Settings, actor
) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    first = await _merge(test_db_env, actor, a, b)
    second = await _merge(test_db_env, actor, c, b)

    await _assert_fails("P0M01", _undo(test_db_env, actor, first))
    assert await _merged_into(test_db_env, a) == b

    await _undo(test_db_env, actor, second)
    assert await _merged_into(test_db_env, c) is None
    assert await _undone_at(test_db_env, second) is not None


async def test_state_safety_net_rejects_a_track_that_is_not_where_the_merge_left_it(
    test_db_env: Settings, actor
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE track SET merged_into_id = NULL WHERE id = :id", {"id": a})

    await _assert_fails("P0M10", _undo(test_db_env, actor, merge_id))

    assert await _undone_at(test_db_env, merge_id) is None


async def test_undo_gives_the_artwork_back(test_db_env: Settings, actor) -> None:
    a = await _track(test_db_env, artwork=True)
    b = await _track(test_db_env)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _artwork_of(test_db_env, b) == await _artwork_of(test_db_env, a)

    await _undo(test_db_env, actor, merge_id)

    assert await _artwork_of(test_db_env, b) is None


async def test_an_artwork_changed_after_the_merge_is_left_alone(test_db_env: Settings, actor) -> None:
    a = await _track(test_db_env, artwork=True)
    b = await _track(test_db_env)
    merge_id = await _merge(test_db_env, actor, a, b)
    newer = await _new_artwork(test_db_env)
    await _owner(test_db_env, "UPDATE track SET artwork_id = :art WHERE id = :id", {"art": newer, "id": b})

    await _undo(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _journal_rows(test_db_env, merge_id) == 0
    assert await _artwork_of(test_db_env, b) == newer


async def test_a_compression_changed_after_the_merge_is_left_alone(test_db_env: Settings, actor) -> None:
    a, b, _, _, second = await _chain(test_db_env, actor)
    await _owner(test_db_env, "UPDATE track SET merged_into_id = NULL WHERE id = :id", {"id": a})

    await _undo(test_db_env, actor, second)

    assert await _undone_at(test_db_env, second) is not None
    assert await _merged_into(test_db_env, a) is None
    assert await _merged_into(test_db_env, b) is None
