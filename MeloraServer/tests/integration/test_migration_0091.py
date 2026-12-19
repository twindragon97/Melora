"""Migración 0091: `listenbrainz_instance_state` (salud por capacidad) y su store.

Las pruebas bajan como mucho a `0090_graph_table_names` y dejan la base en `head`, con o sin fallo.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.listenbrainz.state_store import PostgresListenBrainzStateStore
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0090_graph_table_names"
TABLE = "listenbrainz_instance_state"


def _owner(settings: Settings):
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def _privileges(connection, role: str) -> set[str]:
    found = set()
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        allowed = await connection.scalar(
            text("SELECT has_table_privilege(:role, :table, :privilege)"),
            {"role": role, "table": TABLE, "privilege": privilege},
        )
        if allowed:
            found.add(privilege)
    return found


async def test_0091_reaplicar_la_migracion_no_falla_y_los_permisos_son_los_previstos(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        async with engine.connect() as connection:
            assert await _privileges(connection, test_db_env.db_app.user) == {"SELECT"}
            assert await _privileges(connection, test_db_env.db_worker.user) == {"SELECT", "INSERT", "UPDATE"}
    finally:
        await engine.dispose()


async def test_0091_el_check_rechaza_una_capacidad_o_un_motivo_invalidos(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        for statement in (
            "INSERT INTO listenbrainz_instance_state (capability) VALUES ('no_existe')",
            "INSERT INTO listenbrainz_instance_state (capability, last_failure_reason) "
            "VALUES ('tag_tracks', 'inventado')",
        ):
            with pytest.raises(DBAPIError, match="ck_listenbrainz_instance_state"):
                async with engine.begin() as connection:
                    await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def test_0091_el_store_cuenta_la_racha_y_un_exito_la_reinicia(test_db_env: Settings) -> None:
    await apply_migrations()
    owner = _owner(test_db_env)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    store = PostgresListenBrainzStateStore(worker)
    try:
        async with owner.begin() as connection:
            await connection.execute(text(f"DELETE FROM {TABLE}"))
        try:
            await store.record_failure("tag_tracks", "unavailable")
            first = (await store.read())["tag_tracks"]
            await store.record_failure("tag_tracks", "rate_limited")
            second = (await store.read())["tag_tracks"]
            assert (first.consecutive_failures, second.consecutive_failures) == (1, 2)
            assert second.failing_since == first.failing_since is not None
            assert second.last_failure_reason == "rate_limited"

            await store.record_success("tag_tracks")
            after = (await store.read())["tag_tracks"]
            assert after.consecutive_failures == 0
            assert after.failing_since is None and after.last_failure_reason is None
            assert after.last_success_at is not None
        finally:
            async with owner.begin() as connection:
                await connection.execute(text(f"DELETE FROM {TABLE}"))
    finally:
        await worker.dispose()
        await owner.dispose()


async def test_0091_el_store_rechaza_una_capacidad_invalida(test_db_env: Settings) -> None:
    await apply_migrations()
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        with pytest.raises(DBAPIError, match="ck_listenbrainz_instance_state_capability"):
            await PostgresListenBrainzStateStore(worker).record_success("no_existe")
    finally:
        await worker.dispose()


async def test_0091_downgrade_quita_la_tabla_y_volver_a_subir_la_recrea(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        try:
            await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == PREVIOUS
            async with engine.connect() as connection:
                assert await connection.scalar(text("SELECT to_regclass(:t)"), {"t": TABLE}) is None
        finally:
            await apply_migrations()
        assert await _alembic_version(test_db_env) == code_head_revision()
        async with engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass(:t)"), {"t": TABLE}) is not None
    finally:
        await engine.dispose()
