"""P2b-2: los cuatro lectores `*_on` funcionan DENTRO de la transaccion de la instantanea.

`create_database_backup` no se puede probar aqui (`pg_dump` no esta en esta maquina); esto
cubre lo que si: que los lectores usan la conexion que reciben, de modo que el manifiesto
describe el mismo estado que el volcado y no otro.

La prueba de aislamiento mueve `alembic_version` desde otra conexion y lo restaura en un
`finally`. Se eligio ese valor porque `security_journal_state.journal_generation` solo puede
subir (no se podria revertir) y `alembic_version` no tiene disparador. `melora_ci` es
persistente: si el proceso muriera entre el cambio y la restauracion, la base quedaria con la
revision `probe`; por eso el cambio y la restauracion se hacen en transacciones cortas.
"""

from __future__ import annotations

import ast
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import melora
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import read_tombstone_key_versions, read_tombstone_key_versions_on
from melora.data.keyring_check import read_key_versions_in_use, read_key_versions_in_use_on
from melora.data.migrate import apply_migrations
from melora.data.schema_version import read_schema_version_on
from melora.media.playable_assets import read_available_storage_refs_on
from melora.platform.config import Settings
from melora.platform.security_journal.startup import read_mirror_state_on

pytestmark = pytest.mark.asyncio

# La sonda es una revision REAL (el `down_revision` de la cabeza aplicada) y no un texto
# inventado, a proposito: si matan el proceso entre el UPDATE y la restauracion, `melora_ci`
# queda una revision por detras y no en una inexistente (que haria fallar `apply_migrations()`
# con "Can't locate revision"). El fixture autouse vuelve a aplicar la cabeza antes de cada
# prueba, asi que se cura sola. No la cambies por un valor "bonito".
#
# Y esto EXIGE que la cabeza sea idempotente al reaplicarse. Al mover la sonda a la 0079 (P4,
# 2026-11-21) la cabeza paso a ser la 0080, que creaba su funcion con `CREATE FUNCTION` a secas:
# un kill a mitad habria dejado `melora_ci` sin poder migrar ("function already exists"). Por eso
# la 0078 y la 0080 usan `CREATE OR REPLACE`, que ya era la forma de las otras 13 migraciones con
# funciones. Si mueves la sonda, comprueba la forma de la nueva cabeza.
_PROBE_REVISION = "0086_claim_jobs_restore_gate"
_VERSIONS_DIR = Path(melora.__file__).resolve().parent / "migrations" / "versions"


def _migration_links() -> dict[str, str | None]:
    """`revision -> down_revision` de cada migracion, leido con `ast` (sin importarlas)."""
    links: dict[str, str | None] = {}
    for path in _VERSIONS_DIR.glob("*.py"):
        values: dict[str, str | None] = {}
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                if node.target.id in ("revision", "down_revision") and isinstance(node.value, ast.Constant):
                    values[node.target.id] = node.value.value
        if "revision" in values:
            links[values["revision"]] = values.get("down_revision")
    return links


def _assert_probe_is_one_step_behind_head(original: str) -> None:
    """La sonda debe ser el `down_revision` de la cabeza aplicada y su unico hijo, leido de las migraciones.

    Lo segundo cubre una rama (otra migracion colgando de la sonda): con ella la cabeza seguiria
    teniendo la sonda por padre, pero la autorreparacion ya no seria de un paso.
    """
    links = _migration_links()
    assert original in links, f"la cabeza aplicada {original!r} no esta en {_VERSIONS_DIR}"
    parent = links[original]
    assert parent == _PROBE_REVISION, (
        f"la cabeza aplicada es {original!r} y su down_revision es {parent!r}, pero _PROBE_REVISION es "
        f"{_PROBE_REVISION!r}. Pon _PROBE_REVISION = {parent!r}: con un kill a mitad, melora_ci debe "
        "quedar a un solo paso de la cabeza, o apply_migrations() reaplicaria una migracion no "
        "garantizada idempotente."
    )
    children = sorted(revision for revision, down in links.items() if down == _PROBE_REVISION)
    assert children == [original], (
        f"de {_PROBE_REVISION!r} cuelgan {children!r}: hay una rama y la autorreparacion deja de ser "
        "de un paso. Linealiza las migraciones o revisa la sonda."
    )


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@asynccontextmanager
async def _snapshot(url: str) -> AsyncIterator[tuple[AsyncConnection, str]]:
    """Conexion con transaccion REPEATABLE READ e instantanea exportada; se cierra siempre."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="REPEATABLE READ")
            transaction = await connection.begin()
            try:
                snapshot_id = (await connection.execute(text("SELECT pg_export_snapshot()"))).scalar_one()
                yield connection, snapshot_id
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            assert (await connection.scalar(text("SELECT current_database()"))) == settings.db_name
            result = await connection.execute(text(sql), params or {})
            return result.fetchall() if result.returns_rows else None
    finally:
        await engine.dispose()


async def _read_all(connection: AsyncConnection):
    return (
        await read_mirror_state_on(connection),
        await read_schema_version_on(connection),
        await read_key_versions_in_use_on(connection),
        await read_tombstone_key_versions_on(connection),
    )


async def test_four_readers_work_inside_exported_snapshot(test_db_env: Settings):
    expected_schema = (await _owner_execute(test_db_env, "SELECT version_num FROM alembic_version"))[0][0]
    async with _snapshot(test_db_env.owner_database_url) as (connection, snapshot_id):
        mirror, schema, in_use, tombstone = await _read_all(connection)

        assert snapshot_id
        assert schema == expected_schema
        assert mirror.instance_id and mirror.generation >= 0
        assert isinstance(in_use, frozenset) and isinstance(tombstone, frozenset)
        # Los lectores no cerraron la transaccion: sigue viva y la instantanea sigue exportada.
        assert connection.in_transaction()
        assert (
            await connection.scalar(text("SHOW transaction_isolation"))
        ) == "repeatable read"


async def test_snapshot_isolates_readers_from_concurrent_commit(test_db_env: Settings):
    original = (await _owner_execute(test_db_env, "SELECT version_num FROM alembic_version"))[0][0]
    assert original != _PROBE_REVISION
    _assert_probe_is_one_step_behind_head(original)
    async with _snapshot(test_db_env.owner_database_url) as (connection, _snapshot_id):
        try:
            await _owner_execute(
                test_db_env,
                "UPDATE alembic_version SET version_num = :probe",
                {"probe": _PROBE_REVISION},
            )
            inside = await read_schema_version_on(connection)
            outside_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
            try:
                async with outside_engine.connect() as outside:
                    own_engine_view = await read_schema_version_on(outside)
            finally:
                await outside_engine.dispose()
        finally:
            await _owner_execute(
                test_db_env,
                "UPDATE alembic_version SET version_num = :original",
                {"original": original},
            )
    assert inside == original, "la instantanea debe seguir viendo el valor viejo"
    assert own_engine_view == _PROBE_REVISION, "un lector con motor propio ve el valor nuevo"
    restored = (await _owner_execute(test_db_env, "SELECT version_num FROM alembic_version"))[0][0]
    assert restored == original


async def test_backup_role_can_export_snapshot_and_read(test_db_env: Settings):
    if test_db_env.db_backup.password is None:
        pytest.skip(
            "falta la contrasena de melora_backup: hay que exponer MELORA_DB_BACKUP_PASSWORD "
            "al entorno de pruebas; sin ella esta prueba no comprueba el rol de copia"
        )
    async with _snapshot(test_db_env.backup_database_url) as (connection, snapshot_id):
        mirror, schema, _in_use, _tombstone = await _read_all(connection)
        assert snapshot_id
        assert schema
        assert mirror.instance_id


async def test_available_storage_refs_reader_matches_a_direct_read_inside_the_snapshot(test_db_env: Settings):
    expected = sorted(
        {row[0] for row in await _owner_execute(test_db_env, "SELECT storage_ref FROM audio_asset WHERE state = 'available'")}
    )
    async with _snapshot(test_db_env.owner_database_url) as (connection, _snapshot_id):
        inside = await read_available_storage_refs_on(connection)
        assert connection.in_transaction()
    assert inside == tuple(expected)


async def test_schema_reader_matches_wrapper_and_applied_revision(test_db_env: Settings):
    applied = (await _owner_execute(test_db_env, "SELECT version_num FROM alembic_version"))[0][0]
    async with _snapshot(test_db_env.owner_database_url) as (connection, _snapshot_id):
        inside = await read_schema_version_on(connection)
    assert inside == applied
    # Las envolturas con motor propio concuerdan con los lectores cuando nada se mueve.
    url = test_db_env.owner_database_url
    async with _snapshot(url) as (connection, _snapshot_id):
        assert await read_key_versions_in_use_on(connection) == await read_key_versions_in_use(url)
        assert await read_tombstone_key_versions_on(connection) == await read_tombstone_key_versions(url)
