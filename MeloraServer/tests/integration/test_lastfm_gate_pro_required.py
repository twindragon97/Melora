"""El SQL del estado "Last.fm exige Pro" en `PostgresGateStore` contra `melora_ci`."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.gate_store import PostgresGateStore
from melora.platform.config import Settings
from tests.integration.seed_playback import insertar_pista
from tests.support.subject_digest import TEST_KEYRING

_RESET = text(
    "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = NULL WHERE id = 1"
)
_COLUMNS = text(
    "SELECT pro_required_since, pro_probe_due_at, love_reconcile_requested_at "
    "FROM lastfm_instance_state WHERE id = 1"
)


@pytest.fixture
async def owner(test_db_env: Settings):
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(_RESET)
    yield engine
    async with engine.begin() as connection:
        await connection.execute(_RESET)
    await engine.dispose()


@pytest.fixture
async def store(test_db_env: Settings, owner):
    engine = create_app_engine(test_db_env)
    yield PostgresGateStore(engine)
    await engine.dispose()


async def _columns(owner):
    async with owner.connect() as connection:
        return (await connection.execute(_COLUMNS)).one()


@pytest.mark.asyncio
async def test_solo_la_primera_transicion_registra(store: PostgresGateStore, owner) -> None:
    results = await asyncio.gather(*(store.record_pro_required(3600.0) for _ in range(5)))
    assert results.count(True) == 1
    row = await _columns(owner)
    assert row.pro_required_since is not None and row.pro_probe_due_at is not None


@pytest.mark.asyncio
async def test_la_reserva_de_la_sonda_solo_la_gana_una_llamada(store: PostgresGateStore, owner) -> None:
    assert await store.reserve_pro_probe(3600.0) is False
    await store.record_pro_required(3600.0)
    assert await store.reserve_pro_probe(3600.0) is False
    async with owner.begin() as connection:
        await connection.execute(text("UPDATE lastfm_instance_state SET pro_probe_due_at = now() WHERE id = 1"))
    results = await asyncio.gather(*(store.reserve_pro_probe(3600.0) for _ in range(5)))
    assert results.count(True) == 1


@pytest.mark.asyncio
async def test_clear_pide_la_reconciliacion_y_renueva_la_cola(store: PostgresGateStore, owner) -> None:
    assert await store.clear_pro_required() is False
    assert (await _columns(owner)).love_reconcile_requested_at is None
    await store.record_pro_required(3600.0)
    assert await store.clear_pro_required() is True
    row = await _columns(owner)
    assert row.pro_required_since is None and row.pro_probe_due_at is None
    assert row.love_reconcile_requested_at is not None
    state = await store.read_state()
    assert state.pro_required is False
    assert state.love_reconcile_requested_at == row.love_reconcile_requested_at


@pytest.mark.asyncio
async def test_clear_renueva_las_filas_pendientes_de_la_cola_y_no_las_que_se_estan_enviando(
    store: PostgresGateStore, owner, test_db_env: Settings
) -> None:
    name = f"pro-gate-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        test_db_env,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
        TEST_KEYRING,
    )
    async with owner.begin() as connection:
        pending_track = await insertar_pista(connection)
        sending_track = await insertar_pista(connection)
        for track_id, state in ((pending_track, "pending"), (sending_track, "sending")):
            await connection.execute(
                text(
                    "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, state, "
                    "created_at, next_attempt_at, claimed_at) VALUES (:u, :t, 'love', 'A', 'T', :s, "
                    "now() - interval '2 days', now() + interval '2 days', "
                    "CASE WHEN :s = 'sending' THEN now() END)"
                ),
                {"u": user_id, "t": track_id, "s": state},
            )
    select_rows = text(
        "SELECT track_id, created_at < now() - interval '1 day' AS old_created, "
        "next_attempt_at > now() + interval '1 day' AS far_next FROM lastfm_love_queue WHERE user_id = :u"
    )
    try:
        await store.record_pro_required(3600.0)
        assert await store.clear_pro_required() is True
        async with owner.connect() as connection:
            rows = {r.track_id: r for r in (await connection.execute(select_rows, {"u": user_id})).all()}
        assert rows[pending_track].old_created is False and rows[pending_track].far_next is False
        assert rows[sending_track].old_created is True and rows[sending_track].far_next is True
    finally:
        async with owner.begin() as connection:
            await connection.execute(text("DELETE FROM lastfm_love_queue WHERE user_id = :u"), {"u": user_id})
            for track_id in (pending_track, sending_track):
                artist = (
                    await connection.execute(
                        text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
                    )
                ).scalar_one()
                await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})


@pytest.mark.asyncio
async def test_el_check_exige_las_dos_columnas_del_aviso_juntas(owner) -> None:
    with pytest.raises(DBAPIError, match="ck_lastfm_instance_state_pro_pair"):
        async with owner.begin() as connection:
            await connection.execute(
                text("UPDATE lastfm_instance_state SET pro_required_since = now() WHERE id = 1")
            )
