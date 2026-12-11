"""Mientras Last.fm exige Pro, las dos caducidades de 14 días de la cola de loves no borran nada."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.love_queue_store import LoveQueueStore
from melora.platform.config import Settings
from tests.integration.seed_playback import insertar_pista
from tests.support.subject_digest import TEST_KEYRING

_WINDOW = timedelta(days=14)
_RESET = text(
    "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = NULL WHERE id = 1"
)


@pytest.fixture
async def env(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_app_engine(test_db_env)
    name = f"love-pro-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        test_db_env,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    async with owner.begin() as connection:
        await connection.execute(_RESET)
        track_id = await insertar_pista(connection)
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :k, :c, 1, 'linked')"
            ),
            {"u": user_id, "n": f"Pro{user_id.hex[:8]}", "k": f"pro{user_id.hex[:8]}", "c": b"\x01sk"},
        )
        # `next_attempt_at` en el futuro: la fila no es reclamable, así que sólo la caducidad puede quitarla.
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, state, "
                "created_at, next_attempt_at) VALUES (:u, :t, 'love', 'A', 'T', 'pending', "
                "now() - interval '15 days', now() + interval '1 day')"
            ),
            {"u": user_id, "t": track_id},
        )
    try:
        yield owner, app_engine, user_id
    finally:
        async with owner.begin() as connection:
            await connection.execute(_RESET)
            await connection.execute(text("DELETE FROM lastfm_love_queue WHERE user_id = :u"), {"u": user_id})
            await connection.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
            artist = (
                await connection.execute(text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id})
            ).scalar_one()
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})
        await app_engine.dispose()
        await owner.dispose()


async def _row_count(owner, user_id: uuid.UUID) -> int:
    async with owner.connect() as connection:
        return (
            await connection.execute(text("SELECT count(*) FROM lastfm_love_queue WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()


@pytest.mark.asyncio
async def test_la_purga_no_borra_la_fila_vieja_con_el_aviso(env) -> None:
    owner, app_engine, user_id = env
    store = LoveQueueStore(app_engine)
    gate = PostgresGateStore(app_engine)
    await gate.record_pro_required(3600.0)
    assert await store.expire_by_window(window=_WINDOW, batch_size=100) == {}
    assert await _row_count(owner, user_id) == 1


@pytest.mark.asyncio
async def test_la_purga_borra_la_fila_vieja_sin_el_aviso(env) -> None:
    owner, app_engine, user_id = env
    counts = await LoveQueueStore(app_engine).expire_by_window(window=_WINDOW, batch_size=100)
    assert counts.get("love", 0) >= 1
    assert await _row_count(owner, user_id) == 0


@pytest.mark.asyncio
async def test_claim_next_no_borra_la_fila_vieja_con_el_aviso(env) -> None:
    owner, app_engine, user_id = env
    await PostgresGateStore(app_engine).record_pro_required(3600.0)
    assert await LoveQueueStore(app_engine).claim_next(user_id, window=_WINDOW) is None
    assert await _row_count(owner, user_id) == 1


@pytest.mark.asyncio
async def test_claim_next_borra_la_fila_vieja_sin_el_aviso(env) -> None:
    owner, app_engine, user_id = env
    assert await LoveQueueStore(app_engine).claim_next(user_id, window=_WINDOW) is None
    assert await _row_count(owner, user_id) == 0
