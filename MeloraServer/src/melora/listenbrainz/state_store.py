"""Salud de ListenBrainz por capacidad: fila por capacidad en `listenbrainz_instance_state`.

El worker anota éxitos y fallos; la API sólo lee. `failing_capabilities` es un cálculo puro que decide qué
capacidades tienen un fallo sostenido (varios fallos seguidos y durante un rato), para dejar de pedirlas.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

#: Un fallo suelto o una racha corta no cuentan: hacen falta las dos condiciones a la vez.
SUSTAINED_FAILURES = 3
SUSTAINED_DURATION = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class CapabilityHealth:
    capability: str
    consecutive_failures: int
    failing_since: datetime | None
    last_success_at: datetime | None
    last_failure_reason: str | None


def failing_capabilities(
    rows: Iterable[CapabilityHealth],
    *,
    now: datetime,
    threshold_failures: int = SUSTAINED_FAILURES,
    threshold_duration: timedelta = SUSTAINED_DURATION,
) -> frozenset[str]:
    return frozenset(
        row.capability
        for row in rows
        if row.consecutive_failures >= threshold_failures
        and row.failing_since is not None
        and now - row.failing_since >= threshold_duration
    )


_SELECT_ALL = text(
    "SELECT capability, consecutive_failures, failing_since, last_success_at, last_failure_reason "
    "FROM listenbrainz_instance_state"
)
# `failing_since` conserva el inicio de la racha: sólo se fija en el primer fallo tras un éxito.
_RECORD_FAILURE = text(
    "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, failing_since, last_failure_reason) "
    "VALUES (:capability, 1, now(), :reason) "
    "ON CONFLICT (capability) DO UPDATE SET "
    "consecutive_failures = listenbrainz_instance_state.consecutive_failures + 1, "
    "failing_since = COALESCE(listenbrainz_instance_state.failing_since, now()), "
    "last_failure_reason = EXCLUDED.last_failure_reason"
)
_RECORD_SUCCESS = text(
    "INSERT INTO listenbrainz_instance_state (capability, consecutive_failures, last_success_at) "
    "VALUES (:capability, 0, now()) "
    "ON CONFLICT (capability) DO UPDATE SET "
    "consecutive_failures = 0, failing_since = NULL, last_failure_reason = NULL, last_success_at = now()"
)


async def read_capability_health(connection: AsyncConnection) -> dict[str, CapabilityHealth]:
    """La salud guardada leída con una conexión que el llamador ya tiene abierta."""
    rows = (await connection.execute(_SELECT_ALL)).all()
    return {row[0]: CapabilityHealth(*row) for row in rows}


class PostgresListenBrainzStateStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read(self) -> dict[str, CapabilityHealth]:
        async with self._engine.connect() as connection:
            return await read_capability_health(connection)

    async def record_success(self, capability: str) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_RECORD_SUCCESS, {"capability": capability})

    async def record_failure(self, capability: str, reason: str) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_RECORD_FAILURE, {"capability": capability, "reason": reason})
