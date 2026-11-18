"""S11a-2 (M24d-2): el paso de `followed_artist` de `catalog_merge_artists` (0074) contra `melora_ci`.

La regla es la de `track_like` (9d de 0071): si el usuario sigue a A y a B, queda una fila en B con el
`followed_at` mas antiguo y el diario guarda lo necesario para que el undo reponga las dos cosas.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import insertar_artista, sembrar
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es fixture)
    _owner,
    _owner_rows,
    actor,
)
from tests.integration.test_user_deletion import _insert_user

_MARK = "m24d-s11a-2"
_BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
_VIEJO = _BASE
_NUEVO = _BASE + timedelta(days=30)

_INSERT_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, 'catalog.artist.merged', 'succeeded', 'artist', "
    ":resource_id, 'user', :user_id, :session_id, CAST(:summary AS jsonb))"
)
_CALL_SQL = text(
    "SELECT merge_id FROM public.catalog_merge_artists("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)


@pytest.fixture
async def mundo(test_db_env: Settings, actor):  # noqa: F811
    """Dos artistas vivos (A, B) y dos usuarios; limpia lo sembrado (`actor` limpia merges y auditoria)."""
    datos: dict = {}

    async def fill(connection) -> None:
        datos["a"] = await insertar_artista(connection, _MARK)
        datos["b"] = await insertar_artista(connection, _MARK)

    await sembrar(test_db_env, fill)
    u1, _ = await _insert_user(test_db_env)
    u2, _ = await _insert_user(test_db_env)
    yield datos["a"], datos["b"], u1, u2
    ids = {"u1": u1, "u2": u2}
    await _owner(test_db_env, "DELETE FROM catalog_merge", {})  # arrastra el diario
    await _owner(test_db_env, "DELETE FROM followed_artist WHERE user_id IN (:u1, :u2)", ids)
    await _owner(test_db_env, f"DELETE FROM artist WHERE name = '{_MARK}'", {})
    await _owner(test_db_env, "DELETE FROM app_user WHERE id IN (:u1, :u2)", ids)


async def _follow(settings: Settings, user_id: uuid.UUID, artist_id: uuid.UUID, followed_at: datetime) -> None:
    await _owner(
        settings,
        "INSERT INTO followed_artist (user_id, artist_id, followed_at) VALUES (:u, :a, :t)",
        {"u": user_id, "a": artist_id, "t": followed_at},
    )


async def _merge_artists(settings: Settings, actor_ids, absorbed: uuid.UUID, survivor: uuid.UUID) -> uuid.UUID:
    user_id, session_id = actor_ids
    merge_id = uuid.uuid4()
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                _INSERT_AUDIT_SQL,
                {
                    "id": uuid.uuid4(),
                    "resource_id": str(absorbed),
                    "user_id": user_id,
                    "session_id": session_id,
                    "summary": json.dumps({"merge_id": str(merge_id)}),
                },
            )
            await connection.execute(
                _CALL_SQL,
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
            )
    finally:
        await engine.dispose()
    return merge_id


async def _follows(settings: Settings, user_id: uuid.UUID) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT artist_id, followed_at FROM followed_artist WHERE user_id = :u ORDER BY artist_id",
        {"u": user_id},
    )
    return [tuple(row) for row in rows]


async def _journal(settings: Settings, merge_id: uuid.UUID) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT user_id, row_key, before, action FROM catalog_merge_moved_row "
        "WHERE merge_id = :m AND table_name = 'followed_artist' ORDER BY seq",
        {"m": merge_id},
    )
    return [tuple(row) for row in rows]


def _key(user_id: uuid.UUID, artist_id: uuid.UUID) -> dict:
    return {"user_id": str(user_id), "artist_id": str(artist_id)}


async def test_follow_sin_colision_pasa_a_b_con_su_fecha(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    assert await _follows(test_db_env, u1) == [(b, _VIEJO)]
    assert await _journal(test_db_env, merge_id) == [
        (u1, _key(u1, b), None, "inserted"),
        (u1, _key(u1, a), {"followed_at": _VIEJO.isoformat()}, "deleted"),
    ]


async def test_follow_con_colision_deja_una_fila_con_la_fecha_mas_antigua(
    test_db_env: Settings, actor, mundo
) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)  # A es el follow mas antiguo
    await _follow(test_db_env, u1, b, _NUEVO)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    assert await _follows(test_db_env, u1) == [(b, _VIEJO)]
    assert await _journal(test_db_env, merge_id) == [
        (u1, _key(u1, b), {"followed_at": _NUEVO.isoformat()}, "updated"),
        (u1, _key(u1, a), {"followed_at": _VIEJO.isoformat()}, "deleted"),
    ]


async def test_dos_usuarios_no_se_mezclan(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, u2 = mundo
    await _follow(test_db_env, u1, a, _NUEVO)  # solo A
    await _follow(test_db_env, u2, a, _VIEJO)  # los dos
    await _follow(test_db_env, u2, b, _NUEVO)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    assert await _follows(test_db_env, u1) == [(b, _NUEVO)]
    assert await _follows(test_db_env, u2) == [(b, _VIEJO)]
    journal = await _journal(test_db_env, merge_id)
    assert sorted((str(row[0]), row[3]) for row in journal) == sorted(
        [(str(u1), "inserted"), (str(u1), "deleted"), (str(u2), "updated"), (str(u2), "deleted")]
    )
    assert all(row[0] is not None for row in journal)
