"""M24d I1c-2: paso 11 de `catalog_merge_tracks` (audio y grabacion) contra `melora_ci`.

Importa los helpers del esqueleto. `actor` se importa tambien para que pytest resuelva el fixture en este modulo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_shared import _journal
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401
    _MARK,
    _merge,
    _owner,
    _owner_rows,
    _track,
    actor,
)

_NOW = datetime.now(timezone.utc)
_SOURCE_REF = "m24d-i1c2"


@pytest.fixture
async def audio(test_db_env: Settings, actor):
    """Limpia assets y grabaciones sembrados antes de que `actor` borre pistas y artista."""
    yield
    tracks = f"SELECT id FROM track WHERE title = '{_MARK}'"
    await _owner(test_db_env, f"DELETE FROM track_recording WHERE track_id IN ({tracks})", {})
    await _owner(test_db_env, f"DELETE FROM track_asset WHERE track_id IN ({tracks})", {})
    await _owner(test_db_env, f"DELETE FROM audio_asset WHERE source_ref = '{_SOURCE_REF}'", {})


async def _asset(settings: Settings, state: str = "available") -> uuid.UUID:
    asset_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, codec, bitrate_bps, "
        "sample_rate_hz, channels, duration_ms_measured, source_kind, source_ref, acquired_at, state) "
        f"VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, 'test', '{_SOURCE_REF}', "
        ":now, :state)",
        {"id": asset_id, "sha": asset_id.hex * 2, "now": _NOW, "state": state},
    )
    return asset_id


async def _bind(settings: Settings, track_id: uuid.UUID, asset_id: uuid.UUID, is_primary: bool) -> None:
    await _owner(
        settings,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, :p, 'auto', :now)",
        {"t": track_id, "a": asset_id, "p": is_primary, "now": _NOW},
    )


async def _recording(settings: Settings, track_id: uuid.UUID) -> str:
    video_id = f"v-{uuid.uuid4().hex[:12]}"
    await _owner(
        settings,
        "INSERT INTO track_recording (id, track_id, video_id, confidence, first_seen_at, last_verified_at) "
        "VALUES (:id, :t, :v, 'asserted', :now, :now)",
        {"id": uuid.uuid4(), "t": track_id, "v": video_id, "now": _NOW},
    )
    return video_id


async def _assets_of(settings: Settings, track_id: uuid.UUID) -> dict[uuid.UUID, bool]:
    rows = await _owner_rows(
        settings, "SELECT asset_id, is_primary FROM track_asset WHERE track_id = :t", {"t": track_id}
    )
    return {row[0]: row[1] for row in rows}


async def _video_of(settings: Settings, track_id: uuid.UUID) -> str | None:
    rows = await _owner_rows(settings, "SELECT video_id FROM track_recording WHERE track_id = :t", {"t": track_id})
    return rows[0][0] if rows else None


async def _outcome(settings: Settings, merge_id: uuid.UUID) -> tuple:
    rows = await _owner_rows(
        settings, "SELECT audio_outcome, audio_asset_ids FROM catalog_merge WHERE id = :m", {"m": merge_id}
    )
    return tuple(rows[0])


async def test_survivor_with_the_same_non_primary_asset_ends_with_exactly_one_primary(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    asset = await _asset(test_db_env)
    await _bind(test_db_env, a, asset, True)
    await _bind(test_db_env, b, asset, False)

    merge_id = await _merge(test_db_env, actor, a, b)

    final = await _assets_of(test_db_env, b)
    assert final == {asset: True}
    assert sum(final.values()) == 1
    assert await _assets_of(test_db_env, a) == {}
    # El asset compartido no se mueve pero B hereda el `is_primary`: entra en audio_asset_ids como promovido.
    assert await _outcome(test_db_env, merge_id) == ("take_absorbed", [asset])
    journal = await _journal(test_db_env, merge_id, "track_asset")
    assert [(row[1], row[3]) for row in journal] == [
        ({"track_id": str(a), "asset_id": str(asset)}, "deleted"),
        ({"track_id": str(b), "asset_id": str(asset)}, "updated"),
    ]
    assert journal[1][2] == {"is_primary": False}
    assert all(row[0] is None for row in journal)


async def test_the_three_audio_outcomes_and_their_journal(test_db_env: Settings, actor, audio) -> None:
    keep_a, keep_b, take_a, take_b, none_a, none_b = [await _track(test_db_env) for _ in range(6)]
    await _bind(test_db_env, keep_b, await _asset(test_db_env), True)
    await _bind(test_db_env, keep_a, await _asset(test_db_env), True)
    taken = await _asset(test_db_env)
    await _bind(test_db_env, take_a, taken, True)
    for track in (keep_a, keep_b, take_a, none_a):
        await _recording(test_db_env, track)

    keep_id = await _merge(test_db_env, actor, keep_a, keep_b)
    take_id = await _merge(test_db_env, actor, take_a, take_b)
    none_id = await _merge(test_db_env, actor, none_a, none_b)

    assert (await _outcome(test_db_env, keep_id))[0] == "keep_survivor"
    assert (await _outcome(test_db_env, take_id))[0] == "take_absorbed"
    assert (await _outcome(test_db_env, none_id))[0] == "none"
    for merge_id in (keep_id, none_id):
        assert await _journal(test_db_env, merge_id, "track_asset") == []
        assert await _journal(test_db_env, merge_id, "track_recording") == []
    assert await _assets_of(test_db_env, take_b) == {taken: True}


async def test_recordings_cross_between_the_two_tracks_and_video_ids_do_not_change(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    video_a = await _recording(test_db_env, a)
    video_b = await _recording(test_db_env, b)
    ids = {
        row[0]: row[1]
        for row in await _owner_rows(
            test_db_env, "SELECT video_id, id FROM track_recording WHERE track_id IN (:a, :b)", {"a": a, "b": b}
        )
    }

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _video_of(test_db_env, b) == video_a
    assert await _video_of(test_db_env, a) == video_b
    journal = await _journal(test_db_env, merge_id, "track_recording")
    assert [(row[0], row[3]) for row in journal] == [(None, "deleted"), (None, "updated"), (None, "inserted")]
    assert journal[0][1] == {"id": str(ids[video_b])}
    assert journal[0][2]["video_id"] == video_b
    assert journal[1][1] == {"id": str(ids[video_a])}
    assert journal[1][2] == {"track_id": str(a)}
    assert journal[2][1] == {"id": str(ids[video_b])}


async def test_recording_of_the_absorbed_just_moves_when_the_survivor_has_none(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _bind(test_db_env, a, await _asset(test_db_env), True)
    video_a = await _recording(test_db_env, a)

    merge_id = await _merge(test_db_env, actor, a, b)

    assert await _video_of(test_db_env, b) == video_a
    assert await _video_of(test_db_env, a) is None
    journal = await _journal(test_db_env, merge_id, "track_recording")
    assert [(row[0], row[3]) for row in journal] == [(None, "updated")]


async def test_survivor_with_an_unavailable_primary_is_demoted_and_ends_with_one_primary(
    test_db_env: Settings, actor, audio
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    stale = await _asset(test_db_env, "quarantined")
    fresh = await _asset(test_db_env)
    await _bind(test_db_env, b, stale, True)
    await _bind(test_db_env, a, fresh, True)

    merge_id = await _merge(test_db_env, actor, a, b)

    final = await _assets_of(test_db_env, b)
    assert final == {stale: False, fresh: True}
    assert sum(final.values()) == 1
    journal = await _journal(test_db_env, merge_id, "track_asset")
    demotion = [row for row in journal if row[3] == "updated" and row[2] == {"is_primary": True}]
    assert [row[1] for row in demotion] == [{"track_id": str(b), "asset_id": str(stale)}]


async def test_audio_asset_ids_lists_only_the_moved_assets(test_db_env: Settings, actor, audio) -> None:
    take_a, take_b, keep_a, keep_b, none_a, none_b = [await _track(test_db_env) for _ in range(6)]
    primary, extra, shared = [await _asset(test_db_env) for _ in range(3)]
    await _bind(test_db_env, take_a, primary, True)
    await _bind(test_db_env, take_a, extra, False)
    await _bind(test_db_env, take_a, shared, False)
    await _bind(test_db_env, take_b, shared, False)
    await _bind(test_db_env, keep_a, await _asset(test_db_env), True)
    await _bind(test_db_env, keep_b, await _asset(test_db_env), True)

    take_id = await _merge(test_db_env, actor, take_a, take_b)
    keep_id = await _merge(test_db_env, actor, keep_a, keep_b)
    none_id = await _merge(test_db_env, actor, none_a, none_b)

    outcome, moved = await _outcome(test_db_env, take_id)
    assert outcome == "take_absorbed"
    assert sorted(moved) == sorted([primary, extra])
    assert await _outcome(test_db_env, keep_id) == ("keep_survivor", [])
    assert await _outcome(test_db_env, none_id) == ("none", [])
