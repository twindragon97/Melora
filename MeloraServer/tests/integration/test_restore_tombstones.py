"""Paso 3 de la reconciliacion (ADR-0004 §8.4): devolver los tombstones del diario a `user_tombstone`.

`melora_ci` es compartida: cada prueba trabaja dentro de una transaccion del dueno que se deshace siempre.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.security_journal.reconcile import (
    EffectiveRecord,
    JournalReconciliationError,
    restore_tombstones,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def connection(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
        # La funcion 0078 solo escribe con la reconciliacion reclamada; se deshace con el rollback de abajo.
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', "
                "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
            )
        )
        try:
            yield conn
        finally:
            await conn.rollback()
    await engine.dispose()


def _record(generation: int, **overrides) -> EffectiveRecord:
    digest = secrets.token_bytes(32)
    tombstone = {
        "id": str(uuid.uuid4()),
        "subject_digest": digest.hex(),
        "digest_key_version": 1,
        "pseudonym": generate_pseudonym(),
        "deleted_at": "2026-11-01T10:20:30.123456Z",
    }
    tombstone.update(overrides)
    return EffectiveRecord(
        generation=generation,
        subject_digest=digest,
        digest_key_version=1,
        at="2026-11-01T10:20:30.123456Z",
        payload={"tombstone": tombstone},
    )


async def _rows(connection: AsyncConnection, records: list[EffectiveRecord]):
    return (
        await connection.execute(
            text(
                "SELECT id, subject_digest, digest_key_version, pseudonym, deleted_at FROM user_tombstone "
                "WHERE subject_digest = ANY(:digests) ORDER BY pseudonym"
            ),
            {"digests": [record.subject_digest for record in records]},
        )
    ).all()


async def test_inserta_los_dos_con_los_valores_del_diario(connection: AsyncConnection) -> None:
    records = [_record(2), _record(3)]
    result = await restore_tombstones(connection, records)
    assert (result.inserted, result.already_present) == (2, 0)
    rows = {bytes(row.subject_digest): row for row in await _rows(connection, records)}
    for record in records:
        expected = record.payload["tombstone"]
        row = rows[record.subject_digest]
        assert str(row.id) == expected["id"]
        assert row.pseudonym == expected["pseudonym"]
        assert row.digest_key_version == 1
        assert row.deleted_at == datetime(2026, 11, 1, 10, 20, 30, 123456, tzinfo=timezone.utc)


async def test_repetir_no_cambia_nada(connection: AsyncConnection) -> None:
    records = [_record(2), _record(3)]
    await restore_tombstones(connection, records)
    before = await _rows(connection, records)
    result = await restore_tombstones(connection, records)
    assert (result.inserted, result.already_present) == (0, 2)
    assert await _rows(connection, records) == before


async def test_una_fila_existente_con_los_mismos_valores_cuenta_como_ya_estaba(connection: AsyncConnection) -> None:
    present, missing = _record(2), _record(3)
    await restore_tombstones(connection, [present])
    result = await restore_tombstones(connection, [present, missing])
    assert (result.inserted, result.already_present) == (1, 1)


async def test_una_fila_existente_con_otro_seudonimo_falla_cerrado(connection: AsyncConnection) -> None:
    record = _record(2)
    await restore_tombstones(connection, [record])
    other = generate_pseudonym()
    await connection.execute(
        text("UPDATE user_tombstone SET pseudonym = :p WHERE subject_digest = :d"),
        {"p": other, "d": record.subject_digest},
    )
    with pytest.raises(JournalReconciliationError) as raised:
        await restore_tombstones(connection, [record])
    message = str(raised.value)
    assert "1 tombstone" in message
    assert other not in message
    assert record.payload["tombstone"]["pseudonym"] not in message
    assert record.subject_digest.hex() not in message


async def test_un_digest_que_no_mide_32_bytes_da_un_error_claro(connection: AsyncConnection) -> None:
    short = secrets.token_bytes(16)
    record = _record(2, subject_digest=short.hex())
    record = EffectiveRecord(record.generation, short, 1, record.at, record.payload)
    with pytest.raises(JournalReconciliationError, match="32 bytes"):
        await restore_tombstones(connection, [record])


async def test_un_seudonimo_con_mala_forma_da_un_error_claro(connection: AsyncConnection) -> None:
    with pytest.raises(JournalReconciliationError, match="seudonimo"):
        await restore_tombstones(connection, [_record(2, pseudonym="deleted-user:abc")])


async def test_un_payload_sin_tombstone_da_un_error_claro(connection: AsyncConnection) -> None:
    record = _record(2)
    broken = EffectiveRecord(record.generation, record.subject_digest, 1, record.at, {})
    with pytest.raises(JournalReconciliationError, match="tombstone"):
        await restore_tombstones(connection, [broken])
