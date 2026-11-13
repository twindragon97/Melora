"""Migracion 0070 (M24d S1a): CHECK de las tablas del merge y grants de `melora_app`, contra `melora_ci`."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.user_deletion import delete_user
from melora.platform.config import Settings
from tests.integration.test_user_deletion import _insert_user, _new_keyring

_NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    yield
    await _owner_run(test_db_env, "DELETE FROM catalog_merge", {})
    await _owner_run(test_db_env, "DELETE FROM track WHERE title = 'm24d-0070'", {})
    await _owner_run(test_db_env, "DELETE FROM artist WHERE name = 'm24d-0070'", {})


async def _owner_run(settings: Settings, sql: str, params: dict) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    finally:
        await engine.dispose()


async def _insert_track(settings: Settings) -> uuid.UUID:
    artist_id, track_id = uuid.uuid4(), uuid.uuid4()
    await _owner_run(
        settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, 'm24d-0070', 'm24d-0070', 1, :now)",
        {"id": artist_id, "now": _NOW},
    )
    await _owner_run(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
        "version_type, explicitness, version_label, is_official_audio, variant_key, normalizer_version, "
        "created_at) VALUES (:id, 'm24d-0070', 'm24d-0070', :artist_id, 200000, 'original', 'explicit', "
        "'', true, 'v1', 1, :now)",
        {"id": track_id, "artist_id": artist_id, "now": _NOW},
    )
    return track_id


async def _insert_merge(settings: Settings) -> uuid.UUID:
    merge_id = uuid.uuid4()
    await _owner_run(
        settings,
        "INSERT INTO catalog_merge (id, kind, absorbed_id, survivor_id, audio_outcome, download_cancelled, "
        "merged_at) VALUES (:id, 'track', gen_random_uuid(), gen_random_uuid(), 'none', false, :now)",
        {"id": merge_id, "now": _NOW},
    )
    return merge_id


async def _insert_moved_row(settings: Settings, merge_id: uuid.UUID, table_name: str) -> None:
    await _owner_run(
        settings,
        "INSERT INTO catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action) "
        "VALUES (:merge_id, 1, :table_name, NULL, '{}'::jsonb, NULL, 'updated')",
        {"merge_id": merge_id, "table_name": table_name},
    )


async def test_track_cannot_be_merged_into_itself(test_db_env: Settings) -> None:
    track_id = await _insert_track(test_db_env)

    with pytest.raises(IntegrityError, match="ck_track_not_merged_into_self"):
        await _owner_run(
            test_db_env, "UPDATE track SET merged_into_id = id WHERE id = :id", {"id": track_id}
        )


async def test_private_moved_row_requires_a_user(test_db_env: Settings) -> None:
    merge_id = await _insert_merge(test_db_env)

    with pytest.raises(IntegrityError, match="ck_catalog_merge_moved_row_private_owner"):
        await _insert_moved_row(test_db_env, merge_id, "track_like")


async def test_catalog_moved_row_accepts_null_user(test_db_env: Settings) -> None:
    merge_id = await _insert_merge(test_db_env)

    await _insert_moved_row(test_db_env, merge_id, "album_track")


async def test_app_role_has_no_privilege_on_moved_rows_and_only_select_on_merge(
    test_db_env: Settings,
) -> None:
    app_role = test_db_env.db_app.user
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:

            async def has(table: str, privilege: str) -> bool:
                return bool(
                    await connection.scalar(
                        text("SELECT has_table_privilege(:role, :table, :privilege)"),
                        {"role": app_role, "table": f"public.{table}", "privilege": privilege},
                    )
                )

            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                assert not await has("catalog_merge_moved_row", privilege), privilege
            assert await has("catalog_merge", "SELECT")
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not await has("catalog_merge", privilege), privilege
    finally:
        await engine.dispose()


async def test_deleting_the_account_removes_its_moved_rows_through_the_cascade(
    test_db_env: Settings,
) -> None:
    # H3: `catalog_merge_moved_row` no esta en `USER_SCOPED_TABLES` (melora_app no tiene privilegios
    # sobre ella); el borrado de la cuenta tiene que llevarsela igualmente por la FK en cascada.
    user_id, username = await _insert_user(test_db_env)
    merge_id = await _insert_merge(test_db_env)
    await _owner_run(
        test_db_env,
        "INSERT INTO catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action) "
        "VALUES (:merge_id, 1, 'track_like', :user_id, '{}'::jsonb, NULL, 'updated')",
        {"merge_id": merge_id, "user_id": user_id},
    )
    assert await _count_moved_rows(test_db_env, user_id) == 1

    try:
        await delete_user(test_db_env, _new_keyring(), username)

        assert await _count_moved_rows(test_db_env, user_id) == 0
    finally:
        await _owner_run(
            test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry", {}
        )
        await _owner_run(test_db_env, "DELETE FROM keyring_check", {})
        await _owner_run(test_db_env, "DELETE FROM app_user WHERE id = :id", {"id": user_id})


async def _count_moved_rows(settings: Settings, user_id: uuid.UUID) -> int:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return int(
                await connection.scalar(
                    text("SELECT count(*) FROM catalog_merge_moved_row WHERE user_id = :id"),
                    {"id": user_id},
                )
            )
    finally:
        await engine.dispose()
