"""M24d I2c: el undo del audio (`track_asset`, `track_recording`) y el bloqueo `audio_changed` (P0M02) contra `melora_ci`."""

from __future__ import annotations

import uuid

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_audio import (  # noqa: F401  (`audio` es una fixture)
    _asset,
    _assets_of,
    _bind,
    _outcome,
    _recording,
    _video_of,
    audio,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _assert_fails,
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)
from tests.integration.test_catalog_undo_merge_gate import _undo


async def _recording_rows(settings: Settings, *tracks: uuid.UUID) -> dict[uuid.UUID, tuple]:
    """track_id -> (id, video_id): las filas enteras, para ver que el `id` tambien vuelve."""
    rows = await _owner_rows(
        settings,
        "SELECT track_id, id, video_id FROM track_recording WHERE track_id = ANY(:ts)",
        {"ts": list(tracks)},
    )
    return {row[0]: (row[1], row[2]) for row in rows}


async def _undone_and_journal(settings: Settings, merge_id: uuid.UUID) -> tuple:
    undone = (await _owner_rows(settings, "SELECT undone_at FROM catalog_merge WHERE id = :m", {"m": merge_id}))[0][0]
    count = (
        await _owner_rows(settings, "SELECT count(*) FROM catalog_merge_moved_row WHERE merge_id = :m", {"m": merge_id})
    )[0][0]
    return undone, count


async def test_moved_assets_come_back_to_the_absorbed_with_their_original_is_primary(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    primary, extra = await _asset(test_db_env), await _asset(test_db_env)
    await _bind(test_db_env, a, primary, True)
    await _bind(test_db_env, a, extra, False)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert (await _outcome(test_db_env, merge_id))[0] == "take_absorbed"
    assert await _assets_of(test_db_env, b) == {primary: True, extra: False}

    await _undo(test_db_env, actor, merge_id)

    assert await _assets_of(test_db_env, a) == {primary: True, extra: False}
    assert await _assets_of(test_db_env, b) == {}


async def test_demotion_of_the_survivor_primary_is_restored(test_db_env: Settings, actor, audio) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    stale = await _asset(test_db_env, "quarantined")
    fresh = await _asset(test_db_env)
    await _bind(test_db_env, b, stale, True)
    await _bind(test_db_env, a, fresh, True)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _assets_of(test_db_env, b) == {stale: False, fresh: True}

    await _undo(test_db_env, actor, merge_id)

    assert await _assets_of(test_db_env, b) == {stale: True}
    assert await _assets_of(test_db_env, a) == {fresh: True}


async def test_same_asset_collision_restores_both_rows(test_db_env: Settings, actor, audio) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    asset = await _asset(test_db_env)
    await _bind(test_db_env, a, asset, True)
    await _bind(test_db_env, b, asset, False)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _assets_of(test_db_env, a) == {}
    assert await _assets_of(test_db_env, b) == {asset: True}

    await _undo(test_db_env, actor, merge_id)

    assert await _assets_of(test_db_env, a) == {asset: True}
    assert await _assets_of(test_db_env, b) == {asset: False}


async def test_crossed_recordings_go_back_with_their_ids_and_video_ids(test_db_env: Settings, actor, audio) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    await _recording(test_db_env, a)
    await _recording(test_db_env, b)
    before = await _recording_rows(test_db_env, a, b)
    assert len(before) == 2
    merge_id = await _merge(test_db_env, actor, a, b)
    crossed = await _recording_rows(test_db_env, a, b)
    assert crossed[a][1] == before[b][1] and crossed[b][1] == before[a][1]

    await _undo(test_db_env, actor, merge_id)

    assert await _recording_rows(test_db_env, a, b) == before


async def test_recording_of_the_absorbed_goes_back_and_the_survivor_ends_with_none(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    await _recording(test_db_env, a)
    before = await _recording_rows(test_db_env, a)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _video_of(test_db_env, a) is None

    await _undo(test_db_env, actor, merge_id)

    assert await _recording_rows(test_db_env, a, b) == before
    assert await _video_of(test_db_env, b) is None


async def test_a_moved_asset_removed_from_the_survivor_blocks_the_undo_and_leaves_no_trace(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    primary, extra = await _asset(test_db_env), await _asset(test_db_env)
    await _bind(test_db_env, a, primary, True)
    await _bind(test_db_env, a, extra, False)
    merge_id = await _merge(test_db_env, actor, a, b)
    state_before = await _undone_and_journal(test_db_env, merge_id)
    assert state_before[0] is None and state_before[1] > 0
    await _owner(test_db_env, "DELETE FROM track_asset WHERE track_id = :b AND asset_id = :x", {"b": b, "x": extra})

    await _assert_fails("P0M02", _undo(test_db_env, actor, merge_id))

    assert await _undone_and_journal(test_db_env, merge_id) == state_before
    assert await _assets_of(test_db_env, b) == {primary: True}
    assert await _assets_of(test_db_env, a) == {}


async def test_audio_changed_does_not_block_when_the_merge_did_not_touch_the_audio(
    test_db_env: Settings, actor, audio
) -> None:
    none_a, none_b, keep_a, keep_b = [await _track(test_db_env) for _ in range(4)]
    kept_a, kept_b = await _asset(test_db_env), await _asset(test_db_env)
    await _bind(test_db_env, keep_a, kept_a, True)
    await _bind(test_db_env, keep_b, kept_b, True)
    none_id = await _merge(test_db_env, actor, none_a, none_b)
    keep_id = await _merge(test_db_env, actor, keep_a, keep_b)
    assert await _outcome(test_db_env, none_id) == ("none", [])
    assert await _outcome(test_db_env, keep_id) == ("keep_survivor", [])
    # Aunque el audio de la superviviente cambie despues, el array esta vacio y no hay nada que bloquear.
    await _owner(test_db_env, "DELETE FROM track_asset WHERE track_id = :b", {"b": keep_b})

    await _undo(test_db_env, actor, none_id)
    await _undo(test_db_env, actor, keep_id)

    assert (await _undone_and_journal(test_db_env, keep_id))[0] is not None
    assert await _assets_of(test_db_env, keep_a) == {kept_a: True}


async def test_collision_inherited_asset_is_in_the_block_list(test_db_env: Settings, actor, audio) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    asset = await _asset(test_db_env)
    await _bind(test_db_env, a, asset, True)
    await _bind(test_db_env, b, asset, False)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert await _outcome(test_db_env, merge_id) == ("take_absorbed", [asset])
    state_before = await _undone_and_journal(test_db_env, merge_id)
    await _owner(test_db_env, "DELETE FROM track_asset WHERE track_id = :b AND asset_id = :x", {"b": b, "x": asset})

    await _assert_fails("P0M02", _undo(test_db_env, actor, merge_id))

    assert await _undone_and_journal(test_db_env, merge_id) == state_before


async def test_is_primary_put_back_by_hand_after_the_merge_ends_the_same(
    test_db_env: Settings, actor, audio
) -> None:
    """Si alguien deja a mano la fila de B como estaba antes del merge, el undo no la toca y el resultado es el mismo."""
    a, b = [await _track(test_db_env) for _ in range(2)]
    asset, other = await _asset(test_db_env), await _asset(test_db_env)
    await _bind(test_db_env, a, asset, True)
    await _bind(test_db_env, b, asset, False)
    await _bind(test_db_env, a, other, False)
    merge_id = await _merge(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE track_asset SET is_primary = false WHERE track_id = :b AND asset_id = :x",
        {"b": b, "x": asset},
    )

    await _undo(test_db_env, actor, merge_id)

    assert await _assets_of(test_db_env, a) == {asset: True, other: False}
    assert await _assets_of(test_db_env, b) == {asset: False}


async def test_a_recording_moved_elsewhere_after_the_merge_is_not_deleted_by_the_undo(
    test_db_env: Settings, actor, audio
) -> None:
    """Cubre el `AND track_id = absorbed` de la rama `inserted` de track_recording."""
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    await _recording(test_db_env, a)
    video_b = await _recording(test_db_env, b)
    merge_id = await _merge(test_db_env, actor, a, b)
    # Tras el merge, la grabacion original de B esta en A; alguien la lleva a C.
    await _owner(test_db_env, "UPDATE track_recording SET track_id = :c WHERE track_id = :a", {"c": c, "a": a})
    assert await _video_of(test_db_env, c) == video_b

    await _undo(test_db_env, actor, merge_id)

    assert await _video_of(test_db_env, c) == video_b


async def test_two_primaries_of_the_survivor_both_come_back_as_primary(test_db_env: Settings, actor, audio) -> None:
    """El merge baja TODAS las principales de B, así que el undo tiene que reponerlas todas.

    La guarda de «no crear dos principales» solo debe suprimir una principal creada DESPUÉS por una publicación
    (que no está en el diario), no la hermana que el propio merge bajó.
    """
    a, b = [await _track(test_db_env) for _ in range(2)]
    first, second = await _asset(test_db_env, "quarantined"), await _asset(test_db_env, "quarantined")
    mine = await _asset(test_db_env)
    await _bind(test_db_env, b, first, True)
    await _bind(test_db_env, b, second, True)
    await _bind(test_db_env, a, mine, True)
    before_a, before_b = await _assets_of(test_db_env, a), await _assets_of(test_db_env, b)
    merge_id = await _merge(test_db_env, actor, a, b)
    assert (await _outcome(test_db_env, merge_id))[0] == "take_absorbed"
    assert await _assets_of(test_db_env, b) == {first: False, second: False, mine: True}

    await _undo(test_db_env, actor, merge_id)

    assert await _assets_of(test_db_env, a) == before_a
    assert await _assets_of(test_db_env, b) == before_b == {first: True, second: True}
