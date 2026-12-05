"""Lectura del destino de una restauracion contra PostgreSQL de verdad.

`read_mirror_state_if_present` solo debe devolver `None` cuando la tabla del espejo no existe. Cualquier otro fallo
de base (una tabla sin su fila, una columna ausente, la otra tabla del espejo ausente) tiene que propagarse: tomarlo
por «destino sin migrar» haria pasar por instancia nueva una base que no se pudo leer.

Los casos sin tabla, sin fila o con tabla incompleta viven en un esquema temporal propio de cada prueba, al que el
motor de la prueba apunta con `search_path`: no se toca la tabla real de la base compartida.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import NoResultFound, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.new_instance import NotNewInstanceReason
from melora.backup.new_instance_assessment import assess_new_instance
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, SUBJECTLESS_KIND, build_line
from melora.platform.security_journal.startup import MirrorState, read_mirror_state_if_present

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_COPY_INSTANCE_ID = "11111111-1111-4111-8111-111111111111"
_COPY_MARK = "20261201T100000Z"

SchemaFactory = Callable[[str, str | None], Awaitable[AsyncEngine]]


def _engine(settings: Settings, search_path: str | None = None) -> AsyncEngine:
    connect_args = {} if search_path is None else {"server_settings": {"search_path": search_path}}
    return create_async_engine(settings.owner_database_url, poolclass=NullPool, connect_args=connect_args)


@pytest.fixture
async def temporary_engine(test_db_env: Settings) -> AsyncIterator[SchemaFactory]:
    """Fabrica motores cuyo `search_path` es un esquema temporal propio; los esquemas se borran al terminar.

    `create_table_sql` es el cuerpo de la tabla del espejo que se quiere en ese esquema (`None`: esquema vacio).
    """
    await apply_migrations()
    schemas: list[str] = []
    engines: list[AsyncEngine] = []

    async def create(label: str, create_table_sql: str | None) -> AsyncEngine:
        schema = f"tmp_restore_reading_{label}_{uuid.uuid4().hex[:8]}"
        admin = _engine(test_db_env)
        try:
            async with admin.begin() as connection:
                current = (await connection.execute(text("SELECT current_database()"))).scalar_one()
                assert current == test_db_env.db_name
                await connection.execute(text(f"CREATE SCHEMA {schema}"))
                schemas.append(schema)
                if create_table_sql is not None:
                    await connection.execute(text(f"CREATE TABLE {schema}.security_journal_state ({create_table_sql})"))
        finally:
            await admin.dispose()
        # Con tabla propia, `public` va detras para que la subconsulta del espejo encuentre `security_journal_entry`.
        # Sin tabla, el esquema va solo: no hay ninguna del espejo a la vista.
        engine = _engine(test_db_env, schema if create_table_sql is None else f"{schema},public")
        engines.append(engine)
        return engine

    try:
        yield create
    finally:
        for engine in engines:
            await engine.dispose()
        cleanup = _engine(test_db_env)
        try:
            async with cleanup.begin() as connection:
                for schema in schemas:
                    await connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        finally:
            await cleanup.dispose()


async def _create_complete_table(
    factory: SchemaFactory, label: str, instance_id: uuid.UUID, generation: int
) -> AsyncEngine:
    engine = await factory(label, "instance_id uuid NOT NULL, journal_generation bigint NOT NULL")
    async with engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO security_journal_state (instance_id, journal_generation) VALUES (:id, :generation)"),
            {"id": instance_id, "generation": generation},
        )
    return engine


async def test_reads_the_real_mirror_row(test_db_env: Settings, temporary_engine: SchemaFactory) -> None:
    engine = _engine(test_db_env)
    try:
        async with engine.connect() as connection:
            row = (await connection.execute(
                text("SELECT instance_id, journal_generation FROM security_journal_state"))).one()
        state = await read_mirror_state_if_present(engine)
    finally:
        await engine.dispose()

    assert state is not None
    assert state.instance_id == str(row.instance_id)
    assert state.generation == int(row.journal_generation)


async def test_propagates_when_the_row_is_missing(test_db_env: Settings, temporary_engine: SchemaFactory) -> None:
    # Una tabla sin su fila unica es una anomalia, no un primer arranque.
    engine = await temporary_engine("norow", "instance_id uuid NOT NULL, journal_generation bigint NOT NULL")

    with pytest.raises(NoResultFound):
        await read_mirror_state_if_present(engine)


async def test_propagates_when_only_the_entry_table_is_missing(
    test_db_env: Settings, temporary_engine: SchemaFactory
) -> None:
    # Con `security_journal_state` presente pero sin `security_journal_entry` a la vista, el 42P01 no es «sin migrar».
    engine = await temporary_engine("noentry", "instance_id uuid NOT NULL, journal_generation bigint NOT NULL")
    async with engine.connect() as connection:
        schema = (await connection.execute(text("SELECT current_schema()"))).scalar_one()
    async with engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO security_journal_state (instance_id, journal_generation) VALUES (:id, 1)"),
            {"id": uuid.uuid4()},
        )
    isolated = _engine(test_db_env, schema)

    try:
        with pytest.raises(ProgrammingError, match="security_journal_entry"):
            await read_mirror_state_if_present(isolated)
    finally:
        await isolated.dispose()


async def test_returns_none_when_the_table_is_missing(test_db_env: Settings, temporary_engine: SchemaFactory) -> None:
    # El esquema temporal va solo en el `search_path`: ni `security_journal_state` ni `security_journal_entry`.
    engine = await temporary_engine("notable", None)

    assert await read_mirror_state_if_present(engine) is None


async def test_propagates_any_other_database_error(test_db_env: Settings, temporary_engine: SchemaFactory) -> None:
    # La tabla existe pero le falta `journal_generation`: el error es «does not exist» de una COLUMNA, no de la tabla.
    engine = await temporary_engine("nocolumn", "instance_id uuid NOT NULL")

    with pytest.raises(ProgrammingError, match="journal_generation"):
        await read_mirror_state_if_present(engine)


def _first_start_journal(instance_id: uuid.UUID) -> str:
    line, _ = build_line(
        kind=SUBJECTLESS_KIND, instance_id=instance_id, generation=1,
        at=datetime(2026, 1, 1, tzinfo=timezone.utc), subject_digest=None, digest_key_version=None,
        payload={}, prev=GENESIS_PREV,
    )
    return line


def _assess_against(engine: AsyncEngine, tmp_path: Path, destination_instance_id: uuid.UUID):
    copy_directory = tmp_path / "backups" / _COPY_INSTANCE_ID / _COPY_MARK
    copy_directory.mkdir(parents=True)
    journal_file = tmp_path / "journal.jsonl"
    # `write_bytes`: el diario exige `\n` exacto y `write_text` lo traduce a CRLF en Windows.
    journal_file.write_bytes((_first_start_journal(destination_instance_id) + "\n").encode("utf-8"))

    def read_destination_state() -> MirrorState | None:
        return asyncio.run(read_mirror_state_if_present(engine))

    return lambda: assess_new_instance(
        copy_directory=copy_directory,
        copy_instance_id=_COPY_INSTANCE_ID,
        backup_root=tmp_path / "backups",
        keyring=_KEYRING,
        journal_file=journal_file,
        checkpoint_file=tmp_path / "journal.checkpoint",
        read_destination_state=read_destination_state,
    )


async def test_first_start_destination_is_recognised_as_new(
    test_db_env: Settings, temporary_engine: SchemaFactory, tmp_path: Path
) -> None:
    destination_id = uuid.uuid4()
    engine = await _create_complete_table(temporary_engine, "first", destination_id, 1)

    # El lector del destino corre en el bucle propio de un hilo; `NullPool` abre una conexion por uso, sin
    # conexiones ligadas al bucle de la prueba.
    assessment = await asyncio.to_thread(_assess_against(engine, tmp_path, destination_id))

    assert assessment.could_not_check is None
    assert assessment.verdict is not None
    assert assessment.verdict.reasons == ()
    assert assessment.verdict.is_new_instance


async def test_generation_above_one_is_reported_with_its_reason(
    test_db_env: Settings, temporary_engine: SchemaFactory, tmp_path: Path
) -> None:
    destination_id = uuid.uuid4()
    engine = await _create_complete_table(temporary_engine, "above", destination_id, 2)

    assessment = await asyncio.to_thread(_assess_against(engine, tmp_path, destination_id))

    assert assessment.verdict is not None
    assert not assessment.verdict.is_new_instance
    assert NotNewInstanceReason.JOURNAL_GENERATION_ABOVE_ONE in assessment.verdict.reasons


async def test_real_destination_database_is_judged_by_its_own_generation(
    test_db_env: Settings, temporary_engine: SchemaFactory, tmp_path: Path
) -> None:
    """Contra la tabla real de `melora_b_ci`: el veredicto sigue a su generacion, sea la que sea."""
    engine = _engine(test_db_env)
    try:
        state = await read_mirror_state_if_present(engine)
    finally:
        await engine.dispose()
    assert state is not None

    reader_engine = _engine(test_db_env)
    try:
        assessment = await asyncio.to_thread(_assess_against(reader_engine, tmp_path, uuid.UUID(state.instance_id)))
    finally:
        await reader_engine.dispose()

    assert assessment.verdict is not None
    has_history = NotNewInstanceReason.JOURNAL_GENERATION_ABOVE_ONE in assessment.verdict.reasons
    assert has_history == (state.generation > 1)
