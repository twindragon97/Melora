"""Migración 0042 (M20 S1, ADR-0032): origen de playlist, filas sin pista, `playlist_import`.

Todas las pruebas dejan la base en `head` al terminar, con o sin fallo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import (
    _alembic_version,
    _seed_user_artist_track_album,
    _table_exists,
)

SPOTIFY_ID = "37i9dQZF1DXcBWIGoYBM5M"
PREVIOUS = "0041_drop_saved_external_album"


async def _seed_playlist(connection, user_id: uuid.UUID, **origin) -> uuid.UUID:
    playlist_id = uuid.uuid4()
    columns = ["id", "user_id", "name", *origin]
    placeholders = [":id", ":u", "'p0042'", *(f":{key}" for key in origin)]
    await connection.execute(
        text(f"INSERT INTO playlist ({', '.join(columns)}) VALUES ({', '.join(placeholders)})"),
        {"id": playlist_id, "u": user_id, **origin},
    )
    return playlist_id


async def _insert_resolution(
    connection, user_id: uuid.UUID, source_reference: str, state: str = "queued"
) -> uuid.UUID:
    resolution_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, "
            "request_kind, requested_by_user_id, state) "
            "VALUES (:id, 't0042', '[]'::jsonb, :s, 'import', :u, :state)"
        ),
        {"id": resolution_id, "s": source_reference, "u": user_id, "state": state},
    )
    return resolution_id


async def _insert_item(
    connection, playlist_id: uuid.UUID, position: int, *, track_id=None, resolution_id=None
) -> None:
    await connection.execute(
        text(
            "INSERT INTO playlist_item (id, playlist_id, track_id, resolution_id, position) "
            "VALUES (:id, :p, :t, :r, :pos)"
        ),
        {"id": uuid.uuid4(), "p": playlist_id, "t": track_id, "r": resolution_id, "pos": position},
    )


async def _cleanup(engine, user_id, artist_id, album_id) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM playlist_import WHERE user_id = :u"), {"u": user_id})
        await connection.execute(
            text("DELETE FROM playlist_item WHERE playlist_id IN "
                 "(SELECT id FROM playlist WHERE user_id = :u)"),
            {"u": user_id},
        )
        await connection.execute(text("DELETE FROM playlist WHERE user_id = :u"), {"u": user_id})
        await connection.execute(
            text("DELETE FROM match_resolution WHERE requested_by_user_id = :u"), {"u": user_id}
        )
        await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
        await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
        await connection.execute(
            text("DELETE FROM track_recording WHERE track_id IN "
                 "(SELECT id FROM track WHERE primary_artist_id = :a)"),
            {"a": artist_id},
        )
        await connection.execute(
            text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
        )
        await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})


async def test_0042_checks_indices_y_downgrade_con_y_sin_filas_sin_pista(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
    assert await _table_exists(test_db_env, "playlist_import")

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
            connection, "t0042"
        )
    try:
        # CHECK de origen «todas o ninguna»: a medias se rechaza.
        with pytest.raises(IntegrityError, match="ck_playlist_origin_all_or_none"):
            async with engine.begin() as connection:
                await _seed_playlist(connection, user_id, origin_provider="spotify")
        async with engine.begin() as connection:
            await _seed_playlist(
                connection,
                user_id,
                origin_provider="spotify",
                origin_external_id=SPOTIFY_ID,
                imported_at=datetime.now(timezone.utc),
            )
            # No único a propósito: dos copias vivas de la misma playlist son válidas.
            playlist_id = await _seed_playlist(
                connection,
                user_id,
                origin_provider="spotify",
                origin_external_id=SPOTIFY_ID,
                imported_at=datetime.now(timezone.utc),
            )

        # CHECK de ítem: ni pista ni expediente se rechaza.
        with pytest.raises(IntegrityError, match="ck_playlist_item_track_or_resolution"):
            async with engine.begin() as connection:
                await _insert_item(connection, playlist_id, 0)

        # Índice único de expedientes abiertos sin pista.
        async with engine.begin() as connection:
            resolution_id = await _insert_resolution(connection, user_id, "spotify:track:abc")
            await _insert_item(connection, playlist_id, 0, resolution_id=resolution_id)
            await _insert_item(connection, playlist_id, 1, track_id=track_id)
        with pytest.raises(IntegrityError, match="uq_match_resolution_open_per_source"):
            async with engine.begin() as connection:
                await _insert_resolution(connection, user_id, "spotify:track:abc", "needs_choice")

        # El downgrade se niega con una fila sin pista y con un expediente `queued`.
        with pytest.raises(Exception, match="filas de playlist sin pista"):
            await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == code_head_revision()

        # Resuelta la fila (en el sitio, como hará el resolvedor), sigue el `queued`.
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE playlist_item SET track_id = :t WHERE resolution_id = :r"),
                {"t": track_id, "r": resolution_id},
            )
        with pytest.raises(Exception, match="expedientes en estado 'queued'"):
            await downgrade_to(PREVIOUS)
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE match_resolution SET state = 'no_candidates' WHERE id = :r"),
                {"r": resolution_id},
            )

        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        assert not await _table_exists(test_db_env, "playlist_import")
        async with engine.begin() as connection:
            columns = (
                await connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'playlist' AND column_name LIKE 'origin%'"
                    )
                )
            ).all()
            assert columns == []
    finally:
        await apply_migrations()
        await _cleanup(engine, user_id, artist_id, album_id)
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()
