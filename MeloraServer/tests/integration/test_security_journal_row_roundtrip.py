"""Linea -> fila del espejo -> linea reconstruida, byte a byte (M25 P5, hipotesis de la auditoria).

La comprobacion de arranque reconstruye con `build_line_from_mirror_row` la linea de las generaciones que el checkpoint no
cubre y la compara con la del fichero. Si una fila escrita por el paso de reproduccion de la reconciliacion
(`replay_journal_into_mirror`: `payload` por `CAST ... AS jsonb`, `at` tomado del texto de la linea) no reconstruyera
su linea exacta, una instancia reconciliada con el checkpoint atrasado quedaria negada en cada arranque.

Fichero aparte y no dentro del escenario de restauracion: ese ejerce el veredicto de la reconciliacion entera, y esto
fija una sola propiedad (el viaje de ida y vuelta) con datos hostiles a `jsonb`, que ahi estorbarian.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.security_journal.format import build_line, parse_line
from melora.platform.security_journal.reconcile import replay_journal_into_mirror
from melora.platform.security_journal.writer import (
    build_line_from_mirror_row,
    any_unjournaled_generation,
    stage,
    unjournaled_generations,
)
from tests.support.mirror_journal import build_chain_lines, read_mirror_rows

pytestmark = pytest.mark.asyncio

# Claves en orden NO alfabetico, un valor de cada tipo y anidamiento: lo que mas puede romper un viaje por jsonb
# (que reordena claves por longitud y luego bytes, y normaliza espacios y numeros).
_HOSTILE_PAYLOAD: dict[str, Any] = {
    "zeta": "texto con acento é y emoji \U0001f3b5",
    "alpha": 7,
    "mid": True,
    "nada": None,
    "lista": [3, "x", None, False, {"b": 1, "a": [2, 1]}],
    "z": {"yy": 1, "x": {"k2": 0, "k1": -12}, "aaa": "v"},
    "largo_largo_largo": False,
}
# Microsegundos que NO son multiplo de 1000: una columna que redondee a milisegundos lo rompe.
_AT_WITH_MICROSECONDS = datetime(2026, 11, 22, 12, 34, 56, 123457, tzinfo=timezone.utc)
_NEW_LINES = 3


async def _mirror_state(owner: AsyncEngine):
    async with owner.connect() as conn:
        state = (await conn.execute(text(
            "SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        rows = await read_mirror_rows(conn, state.journal_generation)
    return state.instance_id, int(state.journal_generation), rows


def _digest(generation: int) -> bytes:
    return bytes([generation % 256]) * 32


async def test_row_written_by_reconciliation_rebuilds_its_line_byte_for_byte(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        instance_id, database_generation, rows = await _mirror_state(owner)
        lines = build_chain_lines(instance_id, rows, database_generation)
        previous = parse_line(lines[-1])["sha256"]
        for offset in range(1, _NEW_LINES + 1):
            generation = database_generation + offset
            line, previous = build_line(
                kind="user_disabled", instance_id=instance_id, generation=generation,
                at=_AT_WITH_MICROSECONDS.replace(microsecond=_AT_WITH_MICROSECONDS.microsecond + offset),
                subject_digest=_digest(generation), digest_key_version=1,
                payload=_HOSTILE_PAYLOAD, prev=previous,
            )
            lines.append(line)

        result = await replay_journal_into_mirror(owner, [parse_line(line) for line in lines])
        assert result.replayed == _NEW_LINES

        async with owner.connect() as conn:
            replayed_rows = await read_mirror_rows(conn, database_generation + _NEW_LINES)
        previous_hash = parse_line(lines[database_generation - 1])["sha256"]
        for generation in range(database_generation + 1, database_generation + _NEW_LINES + 1):
            rebuilt_line, previous_hash = build_line_from_mirror_row(replayed_rows[generation], instance_id, previous_hash)
            assert rebuilt_line == lines[generation - 1]
            assert previous_hash == parse_line(lines[generation - 1])["sha256"]
    finally:
        await owner.dispose()


async def test_row_written_by_stage_rebuilds_its_line_byte_for_byte(test_db_env: Settings):
    """Control: el otro escritor de filas. Si falla este y no el de arriba, el que se rompio es `stage()`."""
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        instance_id, database_generation, rows = await _mirror_state(owner)
        async with owner.begin() as conn:
            generation = await stage(conn, "journal_initialized", _HOSTILE_PAYLOAD, now=_AT_WITH_MICROSECONDS)
        assert generation == database_generation + 1

        async with owner.connect() as conn:
            staged_rows = await read_mirror_rows(conn, generation)
        lines = build_chain_lines(instance_id, rows, database_generation)
        previous_hash = parse_line(lines[-1])["sha256"]
        rebuilt_line, rebuilt_hash = build_line_from_mirror_row(staged_rows[generation], instance_id, previous_hash)
        expected_line, expected_hash = build_line(
            kind="journal_initialized", instance_id=instance_id, generation=generation,
            at=_AT_WITH_MICROSECONDS, subject_digest=None, digest_key_version=None,
            payload=_HOSTILE_PAYLOAD, prev=previous_hash,
        )
        assert rebuilt_line == expected_line
        assert rebuilt_hash == expected_hash
    finally:
        await owner.dispose()


# --- unjournaled_generations contra PostgreSQL real (M25 P6) -------------------------------------------------------
# La consulta usa un `bindparam` expansivo (`generation IN :generations`): ningun otro test la ejecuta de verdad
# (las unitarias parchean la costura y las del purgado la doblan), y es una SQL del camino de una obligacion
# contractual (Last.fm 9.3).

async def _stage_rows(owner: AsyncEngine, count: int) -> list[int]:
    generations: list[int] = []
    for _ in range(count):
        async with owner.begin() as conn:
            generations.append(await stage(conn, "journal_initialized", {"n": len(generations)}, now=_AT_WITH_MICROSECONDS))
    return generations


async def _mark_journaled(owner: AsyncEngine, generations: list[int]) -> None:
    async with owner.begin() as conn:
        for generation in generations:
            await conn.execute(
                text("UPDATE security_journal_entry SET journaled_at = now() WHERE generation = :generation"),
                {"generation": generation},
            )


async def test_unjournaled_generations_returns_only_unflushed_ones_sorted(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        staged = await _stage_rows(owner, 5)
        flushed, pending = [staged[1], staged[3]], [staged[0], staged[2], staged[4]]
        await _mark_journaled(owner, flushed)

        # (6) varias a la vez, pedidas en desorden: expande el bindparam con mas de un valor y ordena.
        assert await unjournaled_generations(owner, list(reversed(staged))) == pending
        # (1) todas sin volcar -> todas, ordenadas aunque se pidan al reves.
        assert await unjournaled_generations(owner, [pending[2], pending[0]]) == [pending[0], pending[2]]
        # (1b) un solo valor.
        assert await unjournaled_generations(owner, [pending[1]]) == [pending[1]]
        # (2) todas volcadas -> ninguna.
        assert await unjournaled_generations(owner, flushed) == []
        # (3) mezcla -> solo las sin volcar (identidad, no recuento).
        assert await unjournaled_generations(owner, [flushed[0], pending[0], flushed[1]]) == [pending[0]]
        # (4) inexistentes -> no se inventan ni revienta; mezcladas con reales, solo estas.
        beyond = staged[-1] + 1000
        assert await unjournaled_generations(owner, [beyond, beyond + 1]) == []
        assert await unjournaled_generations(owner, [beyond, pending[1]]) == [pending[1]]
    finally:
        await owner.dispose()


async def test_any_unjournaled_generation_sees_foreign_rows_and_returns_the_oldest(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        # La consulta no filtra por generacion: las filas sin volcar que dejaron otras pruebas la falsearian.
        async with owner.begin() as conn:
            await conn.execute(text("UPDATE security_journal_entry SET journaled_at = now() WHERE journaled_at IS NULL"))
        staged = await _stage_rows(owner, 4)
        # Las dos primeras volcadas: la mas antigua sin volcar es la tercera, no la primera.
        await _mark_journaled(owner, staged[:2])
        assert await any_unjournaled_generation(owner) == [staged[2]]
        # Todas volcadas -> ninguna.
        await _mark_journaled(owner, staged[2:])
        assert await any_unjournaled_generation(owner) == []
    finally:
        await owner.dispose()


async def test_unjournaled_generations_empty_list_returns_empty_without_touching_the_database():
    class _ExplodingEngine:
        def connect(self):
            raise AssertionError("una lista vacia no debe abrir conexion")

    assert await unjournaled_generations(_ExplodingEngine(), []) == []  # type: ignore[arg-type]
