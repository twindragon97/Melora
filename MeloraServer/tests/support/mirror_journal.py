"""Diario de pruebas que es AUTENTICO para lo que el espejo de `melora_ci` ya tiene (M25 P4 ronda dos, L3).

`melora_ci` es compartida: otras pruebas dejan filas en `security_journal_entry`, y a veces PENDIENTES
(`journaled_at IS NULL`). El paso 2 de la reconciliacion valida cada pendiente contra la linea de su generacion, byte a
byte, asi que un diario sintetico desde la generacion 1 la contradice y la reconciliacion falla cerrada. Eso es lo
correcto en produccion (es una corrupcion); lo fragil era la prueba.

Aqui las generaciones que el espejo tiene se construyen A PARTIR DE SUS FILAS, con la misma conversion que usa el
vaciado de servicio (`build_line_from_mirror_row`), y solo las que faltan se inventan. De paso el escenario ejercita de
verdad el camino de «marcar» del paso 2: una pendiente que ya esta en el fichero se marca en vez de anexarse.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.writer import build_line_from_mirror_row

# (kind, subject_digest, digest_key_version, payload) de una generacion que el espejo no tiene.
SyntheticEntry = tuple[str, bytes | None, int | None, dict[str, Any]]

_MIRROR_ROWS = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry WHERE generation <= :generation ORDER BY generation"
)


async def read_mirror_rows(connection: AsyncConnection, up_to_generation: int) -> dict[int, Any]:
    result = await connection.execute(_MIRROR_ROWS, {"generation": up_to_generation})
    return {int(row.generation): row for row in result}


def default_synthetic_entry(generation: int) -> SyntheticEntry:
    if generation == 1:
        return "journal_initialized", None, None, {}
    return "user_disabled", bytes([generation % 256]) * 32, 1, {}


def build_chain_lines(
    instance_id: uuid.UUID,
    mirror_rows: Mapping[int, Any],
    total: int,
    synthetic_entry: Callable[[int], SyntheticEntry] = default_synthetic_entry,
) -> list[str]:
    """Lineas 1..`total`: autenticas donde hay fila del espejo, y `synthetic_entry(generation)` donde no."""
    previous = GENESIS_PREV
    lines: list[str] = []
    for generation in range(1, total + 1):
        row = mirror_rows.get(generation)
        if row is not None:
            line, previous = build_line_from_mirror_row(row, instance_id, previous)
        else:
            kind, subject, version, payload = synthetic_entry(generation)
            line, previous = build_line(
                kind=kind, instance_id=instance_id, generation=generation,
                at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=generation),
                subject_digest=subject, digest_key_version=version, payload=payload, prev=previous,
            )
        lines.append(line)
    return lines


async def seed_pending_row(owner: AsyncEngine) -> int:
    """Deja una fila pendiente nueva en el espejo, por el camino legal (R-1: contador +1; R-2: `journaled_at` NULL).

    No se puede deshacer (el espejo es append-only), pero la reconciliacion la marca, que es lo que se comprueba.
    Devuelve su generacion.
    """
    async with owner.begin() as conn:
        generation = (await conn.execute(
            text("UPDATE security_journal_state SET journal_generation = journal_generation + 1 "
                 "RETURNING journal_generation"))).scalar_one()
        await conn.execute(
            text("INSERT INTO security_journal_entry (generation, kind, subject_digest, digest_key_version, payload, at) "
                 "VALUES (:generation, 'user_disabled', :digest, 1, '{}'::jsonb, now())"),
            {"generation": generation, "digest": bytes([generation % 256]) * 32},
        )
    return int(generation)
