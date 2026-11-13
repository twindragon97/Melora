"""M24d S2a: esqueleto de `catalog_merge_tracks` (0071) contra `melora_ci`.

La funcion exige una fila de auditoria de la MISMA transaccion y de la misma conexion, asi que cada llamada
abre una transaccion con `melora_app`, escribe la auditoria y llama. Las siembras van con el propietario.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_user_deletion import _INSERT_SESSION_SQL, _insert_user

_NOW = datetime.now(timezone.utc)
_MARK = "m24d-s2a"

_INSERT_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, :action, 'succeeded', 'track', :resource_id, 'user', "
    ":user_id, :session_id, CAST(:summary AS jsonb))"
)
_CALL_SQL = text(
    "SELECT merge_id, audio_outcome, download_cancelled FROM public.catalog_merge_tracks("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)


@pytest.fixture
async def actor(test_db_env: Settings):
    await apply_migrations()
    user_id, _ = await _insert_user(test_db_env)
    session_id = uuid.uuid4()
    await _owner(
        test_db_env,
        _INSERT_SESSION_SQL.text,
        {"id": session_id, "user_id": user_id, "access_token_hash": os.urandom(32)},
    )
    yield user_id, session_id
    await _owner(test_db_env, "DELETE FROM catalog_merge", {})
    await _owner(
        test_db_env,
        f"WITH gone AS (DELETE FROM track WHERE title = '{_MARK}' RETURNING artwork_id) "
        "DELETE FROM artwork WHERE id IN (SELECT artwork_id FROM gone)",
        {},
    )
    await _owner(test_db_env, f"DELETE FROM artist WHERE name = '{_MARK}'", {})
    await _owner(test_db_env, "TRUNCATE audit_event", {})
    await _owner(test_db_env, "DELETE FROM session WHERE id = :id", {"id": session_id})
    await _owner(test_db_env, "DELETE FROM app_user WHERE id = :id", {"id": user_id})


async def _owner(settings: Settings, sql: str, params: dict) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    finally:
        await engine.dispose()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None) -> list:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql), params or {})).all())
    finally:
        await engine.dispose()


async def _track(settings: Settings, *, artwork: bool = False) -> uuid.UUID:
    existing = await _owner_rows(settings, f"SELECT id FROM artist WHERE name = '{_MARK}'")
    if existing:
        artist = existing[0][0]
    else:
        artist = uuid.uuid4()
        await _owner(
            settings,
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            f"VALUES (:id, '{_MARK}', '{_MARK}', 1, :now)",
            {"id": artist, "now": _NOW},
        )
    artwork_id = None
    if artwork:
        artwork_id = uuid.uuid4()
        await _owner(
            settings,
            "INSERT INTO artwork (id, kind, state, content_hash) VALUES (:id, 'cover', 'available', :h)",
            {"id": artwork_id, "h": uuid.uuid4().hex * 2},
        )
    track_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
        "version_type, explicitness, version_label, is_official_audio, variant_key, normalizer_version, "
        f"created_at, artwork_id) VALUES (:id, '{_MARK}', '{_MARK}', :artist, 200000, 'original', "
        "'explicit', '', true, :variant, 1, :now, :artwork)",
        {"id": track_id, "artist": artist, "variant": uuid.uuid4().hex, "now": _NOW, "artwork": artwork_id},
    )
    return track_id


def _sqlstate(error: DBAPIError) -> str | None:
    for candidate in (error.orig, getattr(error.orig, "__cause__", None)):
        for attribute in ("sqlstate", "pgcode"):
            value = getattr(candidate, attribute, None)
            if value:
                return value
    return None


async def _write_audit(connection, actor, absorbed: uuid.UUID, audit_merge_id: uuid.UUID) -> None:
    user_id, session_id = actor
    await connection.execute(
        _INSERT_AUDIT_SQL,
        {
            "id": uuid.uuid4(),
            "action": "catalog.track.merged",
            "resource_id": str(absorbed),
            "user_id": user_id,
            "session_id": session_id,
            "summary": json.dumps({"merge_id": str(audit_merge_id)}),
        },
    )


async def _merge(
    settings: Settings,
    actor,
    absorbed: uuid.UUID,
    survivor: uuid.UUID,
    *,
    audit: str = "ok",
    reason: str | None = None,
) -> uuid.UUID:
    """Una transaccion con su auditoria (`ok`), sin ella (`none`) o con otro merge_id (`other`)."""
    merge_id = uuid.uuid4()
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            if audit == "ok":
                await _write_audit(connection, actor, absorbed, merge_id)
            elif audit == "other":
                await _write_audit(connection, actor, absorbed, uuid.uuid4())
            await connection.execute(
                _CALL_SQL,
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": reason},
            )
    finally:
        await engine.dispose()
    return merge_id


async def _assert_fails(code: str, awaitable) -> None:
    with pytest.raises(DBAPIError) as caught:
        await awaitable
    assert _sqlstate(caught.value) == code, str(caught.value)


async def _merged_into(settings: Settings, track_id: uuid.UUID):
    rows = await _owner_rows(settings, "SELECT merged_into_id FROM track WHERE id = :id", {"id": track_id})
    return rows[0][0]


async def _artwork_of(settings: Settings, track_id: uuid.UUID):
    rows = await _owner_rows(settings, "SELECT artwork_id FROM track WHERE id = :id", {"id": track_id})
    return rows[0][0]


async def test_chain_is_compressed_to_one_hop(test_db_env: Settings, actor) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]

    await _merge(test_db_env, actor, a, b)
    await _merge(test_db_env, actor, b, c)

    assert await _merged_into(test_db_env, a) == c
    assert await _merged_into(test_db_env, b) == c
    assert await _merged_into(test_db_env, c) is None
    merges = await _owner_rows(test_db_env, "SELECT count(*) FROM catalog_merge")
    assert merges[0][0] == 2
    moved = await _owner_rows(
        test_db_env,
        "SELECT row_key ->> 'id', before ->> 'merged_into_id' FROM catalog_merge_moved_row "
        "WHERE table_name = 'track'",
    )
    assert [tuple(row) for row in moved] == [(str(a), str(b))]


async def test_repeating_a_merge_or_merging_a_merged_track_is_stale(test_db_env: Settings, actor) -> None:
    a, b, c = [await _track(test_db_env) for _ in range(3)]
    await _merge(test_db_env, actor, a, b)

    await _assert_fails("P0M10", _merge(test_db_env, actor, a, b))
    await _assert_fails("P0M10", _merge(test_db_env, actor, a, c))
    await _assert_fails("P0M10", _merge(test_db_env, actor, c, a))


async def test_reverse_merge_cannot_create_a_cycle(test_db_env: Settings, actor) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    await _merge(test_db_env, actor, a, b)

    await _assert_fails("P0M10", _merge(test_db_env, actor, b, a))

    assert await _merged_into(test_db_env, a) == b
    assert await _merged_into(test_db_env, b) is None
    selfish = await _owner_rows(test_db_env, "SELECT count(*) FROM track WHERE merged_into_id = id")
    assert selfish[0][0] == 0


async def test_missing_audit_row_is_rejected(test_db_env: Settings, actor) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]

    await _assert_fails("P0M20", _merge(test_db_env, actor, a, b, audit="none"))

    assert await _merged_into(test_db_env, a) is None


async def test_audit_row_with_another_merge_id_is_rejected(test_db_env: Settings, actor) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]

    await _assert_fails("P0M20", _merge(test_db_env, actor, a, b, audit="other"))

    assert await _merged_into(test_db_env, a) is None


async def test_audit_row_committed_in_an_earlier_transaction_is_rejected(
    test_db_env: Settings, actor
) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]
    merge_id = uuid.uuid4()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await _write_audit(connection, actor, a, merge_id)
        with pytest.raises(DBAPIError) as caught:
            async with engine.begin() as connection:
                await connection.execute(
                    _CALL_SQL,
                    {"merge_id": str(merge_id), "absorbed": str(a), "survivor": str(b), "reason": None},
                )
    finally:
        await engine.dispose()

    assert _sqlstate(caught.value) == "P0M20", str(caught.value)
    assert await _merged_into(test_db_env, a) is None


async def test_same_track_on_both_sides_is_invalid_arguments(test_db_env: Settings, actor) -> None:
    a = await _track(test_db_env)

    await _assert_fails("P0M21", _merge(test_db_env, actor, a, a))


async def test_reason_over_500_characters_is_invalid_arguments(test_db_env: Settings, actor) -> None:
    a, b = [await _track(test_db_env) for _ in range(2)]

    await _assert_fails("P0M21", _merge(test_db_env, actor, a, b, reason="x" * 501))
    await _merge(test_db_env, actor, a, b, reason="x" * 500)


async def test_survivor_without_artwork_takes_the_absorbed_one(test_db_env: Settings, actor) -> None:
    a = await _track(test_db_env, artwork=True)
    b = await _track(test_db_env)
    art_a = await _artwork_of(test_db_env, a)

    await _merge(test_db_env, actor, a, b)

    assert await _artwork_of(test_db_env, b) == art_a
    moved = await _owner_rows(
        test_db_env,
        "SELECT before ? 'artwork_id', before ->> 'artwork_id' FROM catalog_merge_moved_row "
        "WHERE row_key ->> 'id' = :id",
        {"id": str(b)},
    )
    assert [tuple(row) for row in moved] == [(True, None)]


async def test_survivor_with_artwork_keeps_its_own(test_db_env: Settings, actor) -> None:
    a = await _track(test_db_env, artwork=True)
    b = await _track(test_db_env, artwork=True)
    art_b = await _artwork_of(test_db_env, b)

    await _merge(test_db_env, actor, a, b)

    assert await _artwork_of(test_db_env, b) == art_b
    moved = await _owner_rows(test_db_env, "SELECT count(*) FROM catalog_merge_moved_row")
    assert moved[0][0] == 0
