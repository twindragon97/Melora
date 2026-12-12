"""SQL de la puerta de Last.fm. Fila única `lastfm_instance_state` (`id = 1`).

La lógica (qué se escribe y cuándo) está en `gate.py`; aquí sólo las sentencias. Nada de esto registra
en logs: no hay secretos, pero tampoco hace falta.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.lastfm.gate import GateState, LastFmGate, StopReason
from melora.lastfm.pacer import PacerSettings
from melora.platform.config import (
    load_pacer_settings,
    load_scrobble_breaker_base_seconds,
    load_scrobble_breaker_max_seconds,
)

_SELECT_STATE = text(
    "SELECT stop_reason, rate_limited_until, consecutive_rate_limits, "
    "pro_required_since, pro_probe_due_at, love_reconcile_requested_at "
    "FROM lastfm_instance_state WHERE id = 1"
)
# El `WHERE ... IS NULL` con `RETURNING` hace que sólo la llamada que transiciona reciba fila.
_RECORD_PRO_REQUIRED = text(
    "UPDATE lastfm_instance_state SET pro_required_since = now(), "
    "pro_probe_due_at = now() + make_interval(secs => :wait) "
    "WHERE id = 1 AND pro_required_since IS NULL RETURNING 1"
)
_RESERVE_PRO_PROBE = text(
    "UPDATE lastfm_instance_state SET pro_probe_due_at = now() + make_interval(secs => :wait) "
    "WHERE id = 1 AND pro_required_since IS NOT NULL AND pro_probe_due_at <= now() RETURNING 1"
)
_REQUEST_LOVE_RECONCILE = text(
    "UPDATE lastfm_instance_state SET love_reconcile_requested_at = now() WHERE id = 1"
)
_CLEAR_PRO_REQUIRED = text(
    "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = now() WHERE id = 1 AND pro_required_since IS NOT NULL RETURNING 1"
)
# Sólo consume la marca que la pasada leyó: si otra recuperación la volvió a poner, no casa y se repite.
_CONSUME_LOVE_RECONCILE = text(
    "UPDATE lastfm_instance_state SET love_reconcile_requested_at = NULL "
    "WHERE id = 1 AND love_reconcile_requested_at = :leida RETURNING 1"
)
# Lo retenido más de la ventana de caducidad se perdería en la primera pasada del purgador.
_REFRESH_PENDING_LOVES = text(
    "UPDATE lastfm_love_queue SET created_at = now(), next_attempt_at = now() WHERE state = 'pending'"
)
_SELECT_STATE_FOR_UPDATE = text(_SELECT_STATE.text + " FOR UPDATE")
# `suspended` no se degrada: sólo `clear-stop` la levanta. Cualquier otra razón sí se sustituye.
_RECORD_STOP = text(
    "UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = :reason "
    "WHERE id = 1 AND stop_reason IS DISTINCT FROM 'suspended' AND stop_reason IS DISTINCT FROM :reason"
)
# Un 29 es una sola escritura: abre o avanza el disyuntor y divide `r` a la vez, así que
# ninguna de las dos cosas puede ocurrir sin la otra.
_RECORD_RATE_LIMIT = text(
    "UPDATE lastfm_instance_state SET consecutive_rate_limits = :count, "
    "rate_limited_until = GREATEST(rate_limited_until, now() + make_interval(secs => :wait)), "
    "rate_per_second = GREATEST(:rate_floor, rate_per_second * :factor), success_streak = 0 "
    "WHERE id = 1"
)
# `RETURNING` de la sonda: sólo una de las llamadas simultáneas recibe fila.
_RESERVE_PROBE = text(
    "UPDATE lastfm_instance_state SET rate_limited_until = now() + make_interval(secs => :wait) "
    "WHERE id = 1 AND rate_limited_until <= now() RETURNING consecutive_rate_limits"
)
_CLOSE_BREAKER = text(
    "UPDATE lastfm_instance_state SET rate_limited_until = NULL, consecutive_rate_limits = 0 WHERE id = 1"
)
_CLEAR_STOP = text(
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL "
    "WHERE id = 1 AND stop_reason = ANY(:reasons) RETURNING stop_reason"
)
_SELECT_RATE = text("SELECT rate_per_second FROM lastfm_instance_state WHERE id = 1")
# Una sola sentencia: las expresiones leen la fila previa, así que dos escritores no pierden incrementos.
#: El `CAST` es necesario: PostgreSQL infiere `:increase` como entero por el lado de la
#: multiplicación, y 0,05 se truncaba a 0, así que la tasa no subía nunca.
_RECORD_SUCCESSES = text(
    "UPDATE lastfm_instance_state SET "
    "rate_per_second = LEAST(:rate_max, rate_per_second "
    "+ ((success_streak + :count) / :after) * CAST(:increase AS double precision)), "
    "success_streak = (success_streak + :count) % :after WHERE id = 1"
)


class PostgresPacerStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read_rate(self) -> float:
        async with self._engine.connect() as connection:
            return (await connection.execute(_SELECT_RATE)).scalar_one()

    async def record_successes(self, count: int, settings: PacerSettings) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                _RECORD_SUCCESSES,
                {
                    "count": count,
                    "after": settings.rate_increase_after,
                    "increase": settings.rate_increase,
                    "rate_max": settings.rate_max,
                },
            )


class PostgresGateStore:
    def __init__(self, engine: AsyncEngine, pacer_settings: PacerSettings | None = None) -> None:
        self._engine = engine
        self._pacer_settings = pacer_settings or PacerSettings()

    async def read_state(self) -> GateState:
        async with self._engine.connect() as connection:
            return await read_gate_state(connection)

    async def record_stop(self, reason: StopReason) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_RECORD_STOP, {"reason": reason.value})

    async def record_rate_limit(self, wait_for: Callable[[int], float]) -> None:
        # La fila bloqueada serializa a quienes cuentan 29 a la vez: ninguno pierde un incremento.
        async with self._engine.begin() as connection:
            row = (await connection.execute(_SELECT_STATE_FOR_UPDATE)).mappings().one()
            count = row["consecutive_rate_limits"] + 1
            await connection.execute(
                _RECORD_RATE_LIMIT,
                {
                    "count": count,
                    "wait": wait_for(count),
                    "rate_floor": self._pacer_settings.rate_floor,
                    "factor": self._pacer_settings.rate_decrease_factor,
                },
            )

    async def reserve_probe(self, wait_for: Callable[[int], float]) -> bool:
        # La espera de la reserva sale del contador leído justo antes; si cambia entre medias sólo
        # se mueve algo el plazo, y la exclusión la da el `WHERE`, no esa lectura.
        count = (await self.read_state()).consecutive_rate_limits
        async with self._engine.begin() as connection:
            result = await connection.execute(_RESERVE_PROBE, {"wait": wait_for(max(count, 1))})
            return result.first() is not None

    async def close_breaker(self) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_CLOSE_BREAKER)

    async def record_pro_required(self, cadence_seconds: float) -> bool:
        async with self._engine.begin() as connection:
            result = await connection.execute(_RECORD_PRO_REQUIRED, {"wait": cadence_seconds})
            return result.first() is not None

    async def reserve_pro_probe(self, cadence_seconds: float) -> bool:
        async with self._engine.begin() as connection:
            result = await connection.execute(_RESERVE_PRO_PROBE, {"wait": cadence_seconds})
            return result.first() is not None

    async def clear_pro_required(self) -> bool:
        async with self._engine.begin() as connection:
            result = await connection.execute(_CLEAR_PRO_REQUIRED)
            if result.first() is None:
                return False
            await connection.execute(_REFRESH_PENDING_LOVES)
            return True

    async def request_love_reconcile(self) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_REQUEST_LOVE_RECONCILE)

    async def consume_love_reconcile(self, requested_at: datetime) -> bool:
        async with self._engine.begin() as connection:
            result = await connection.execute(_CONSUME_LOVE_RECONCILE, {"leida": requested_at})
            return result.first() is not None

    async def clear_stops(self, reasons: tuple[StopReason, ...]) -> bool:
        async with self._engine.begin() as connection:
            result = await connection.execute(_CLEAR_STOP, {"reasons": [r.value for r in reasons]})
            return result.first() is not None


def build_gate(engine: AsyncEngine) -> LastFmGate:
    """La puerta de este proceso, con la base y el tope del disyuntor de la configuración."""
    return LastFmGate(
        PostgresGateStore(engine, load_pacer_settings()),
        base_seconds=load_scrobble_breaker_base_seconds(),
        max_seconds=load_scrobble_breaker_max_seconds(),
    )


async def read_gate_state(connection: AsyncConnection) -> GateState:
    """Lee la fila única de la puerta con la conexión dada, para quien ya tiene una abierta."""
    row = (await connection.execute(_SELECT_STATE)).mappings().one()
    return _state_of(row)


def _state_of(row) -> GateState:  # noqa: ANN001 - fila de SQLAlchemy
    reason = row["stop_reason"]
    return GateState(
        stop_reason=None if reason is None else StopReason(reason),
        rate_limited_until=row["rate_limited_until"],
        consecutive_rate_limits=row["consecutive_rate_limits"],
        pro_required_since=row["pro_required_since"],
        pro_probe_due_at=row["pro_probe_due_at"],
        love_reconcile_requested_at=row["love_reconcile_requested_at"],
    )
