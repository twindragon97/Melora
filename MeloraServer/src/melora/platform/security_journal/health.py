"""Alarma de salud del diario de seguridad (M24a-1a S6, ADR-0039 §6 B1).

Dos senales, ninguna con datos de usuario: cuantas lineas del espejo siguen sin anexar (y desde hace
cuanto) y si el diario se puede escribir ahora. Solo cuentas, una edad y un booleano: ni digests, ni
payloads, ni el mensaje del fallo (puede rozar rutas o claves), solo su clase.

La alarma no se activa por una pendiente recien confirmada: lo normal es que el vaciado tras el commit la
anexe en milisegundos y, si no, el periodico la recoge en `FLUSH_INTERVAL_SECONDS`. Se activa cuando la
mas antigua lleva pendiente mas de `PENDING_GRACE`, que son dos ciclos del vaciado periodico.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.keyring import Keyring
from melora.platform.security_journal.startup import FLUSH_INTERVAL_SECONDS
from melora.platform.security_journal.writer import KindClass, preflight

PENDING_GRACE = timedelta(seconds=2 * FLUSH_INTERVAL_SECONDS)

_PENDING_SQL = text(
    "SELECT count(*) AS pending_lines, min(at) AS oldest_at "
    "FROM security_journal_entry WHERE journaled_at IS NULL"
)


@dataclass(frozen=True, slots=True)
class JournalHealth:
    pending_lines: int
    oldest_pending_age_seconds: int | None
    is_writable: bool
    is_pending_overdue: bool

    @property
    def is_alarm_active(self) -> bool:
        return self.is_pending_overdue or not self.is_writable


async def read_journal_health(
    engine: AsyncEngine,
    journal_file: Path,
    keyring: Keyring,
    *,
    now: datetime | None = None,
    grace: timedelta = PENDING_GRACE,
) -> JournalHealth:
    async with engine.connect() as connection:
        row = (await connection.execute(_PENDING_SQL)).one()
        await connection.rollback()
    pending_lines = int(row.pending_lines)
    oldest_age: timedelta | None = None
    if pending_lines > 0 and row.oldest_at is not None:
        oldest_age = (now or datetime.now(timezone.utc)) - row.oldest_at
    return JournalHealth(
        pending_lines=pending_lines,
        oldest_pending_age_seconds=None if oldest_age is None else max(0, int(oldest_age.total_seconds())),
        # Clase restrictiva: devuelve el fallo en vez de lanzarlo, que es lo que queremos aqui.
        is_writable=preflight(KindClass.RESTRICTIVE, journal_file=journal_file, keyring=keyring) is None,
        is_pending_overdue=oldest_age is not None and oldest_age > grace,
    )
