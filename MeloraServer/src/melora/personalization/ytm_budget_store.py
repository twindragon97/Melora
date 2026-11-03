"""SQL del presupuesto de fondo de YouTube Music (M23b S8, spec m23b §7.2).

Una sola fila compartida (`ytm_background_budget`, `id = 1`): no lleva usuario. Todo el control es
atómico en la propia sentencia, con `now()` del servidor, para que varios workers no se pisen.
Sin registros: nada aquí debe salir a un log.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.personalization.ytm_budget import breaker_delay

YTM_BACKGROUND_RESOLUTIONS_PER_HOUR = 120
YTM_BACKGROUND_CAPACITY = 20
YTM_BACKGROUND_MIN_INTERVAL_SECONDS = 5


class ReserveStatus(StrEnum):
    GRANTED = "granted"
    #: Sin unidad, disyuntor abierto o fila ausente: esperar unos segundos no lo arregla.
    DENIED = "denied"
    #: Sólo falta que pase el espaciado mínimo: esperar `wait_seconds` y reintentar sí lo arregla.
    SPACING = "spacing"


@dataclass(frozen=True, slots=True)
class ReserveResult:
    status: ReserveStatus
    #: Segundos que faltan según el `now()` del servidor; sólo con `SPACING`.
    wait_seconds: float = 0.0

    @property
    def granted(self) -> bool:
        return self.status is ReserveStatus.GRANTED

# Espaciado: `refilled_at` se reescribe en cada reserva concedida, así que es la «última reserva» y la guarda
# `refilled_at <= now() - intervalo` va en la misma sentencia (atómica, sin columna nueva). Una reserva
# rechazada por espaciado no consume. `tokens` se evalúa con los valores antiguos de la fila.
_RESERVE = text(
    "UPDATE ytm_background_budget "
    "SET tokens = LEAST(:capacity, tokens + :rate_per_second * EXTRACT(EPOCH FROM (now() - refilled_at))) - 1, "
    "refilled_at = now() "
    "WHERE id = 1 "
    "AND LEAST(:capacity, tokens + :rate_per_second * EXTRACT(EPOCH FROM (now() - refilled_at))) >= 1 "
    "AND (breaker_open_until IS NULL OR breaker_open_until <= now()) "
    "AND refilled_at <= now() - make_interval(secs => :min_interval_seconds) "
    "RETURNING id"
)
# Sólo diagnóstico de una reserva no concedida; no escribe.
_EXPLAIN_DENIAL = text(
    "SELECT LEAST(:capacity, tokens + :rate_per_second * EXTRACT(EPOCH FROM (now() - refilled_at))) >= 1 AS has_token, "
    "(breaker_open_until IS NULL OR breaker_open_until <= now()) AS breaker_closed, "
    "GREATEST(0, CAST(:min_interval_seconds AS double precision) - EXTRACT(EPOCH FROM (now() - refilled_at))) "
    "AS wait_seconds "
    "FROM ytm_background_budget WHERE id = 1"
)
# Devuelve la racha anterior; el bloqueo de fila de este UPDATE sigue vivo hasta el final de la transacción.
_BUMP_STREAK = text(
    "UPDATE ytm_background_budget SET rate_limited_streak = rate_limited_streak + 1 "
    "WHERE id = 1 RETURNING rate_limited_streak - 1 AS previous_streak"
)
_OPEN_BREAKER = text(
    "UPDATE ytm_background_budget SET breaker_open_until = now() + make_interval(secs => :delay_seconds) "
    "WHERE id = 1"
)
_RESET_STREAK = text("UPDATE ytm_background_budget SET rate_limited_streak = 0 WHERE id = 1")


class PostgresYtmBudgetStore:
    """Reserva, disyuntor y racha del fondo de YouTube Music. Los valores por defecto son los de la spec."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        resolutions_per_hour: int = YTM_BACKGROUND_RESOLUTIONS_PER_HOUR,
        capacity: int = YTM_BACKGROUND_CAPACITY,
        min_interval_seconds: int = YTM_BACKGROUND_MIN_INTERVAL_SECONDS,
    ) -> None:
        self._engine = engine
        self._rate_per_second = resolutions_per_hour / 3600
        self._capacity = capacity
        self._min_interval_seconds = min_interval_seconds

    async def try_reserve(self) -> ReserveResult:
        """Cobra una unidad antes de llamar al proveedor (una llamada que falla también la consume).

        La reserva es una sola sentencia atómica. Si no se concede, una lectura posterior sólo **explica** por qué:
        `DENIED` si no hay unidad, el disyuntor está abierto o la fila `id = 1` no existe (no lanza), y `SPACING`
        con los segundos que faltan si lo único que impide la reserva es el espaciado mínimo.
        """
        params = {
            "capacity": self._capacity,
            "rate_per_second": self._rate_per_second,
            "min_interval_seconds": self._min_interval_seconds,
        }
        async with self._engine.begin() as connection:
            if (await connection.execute(_RESERVE, params)).first() is not None:
                return ReserveResult(ReserveStatus.GRANTED)
            row = (await connection.execute(_EXPLAIN_DENIAL, params)).first()
            if row is None or not row.has_token or not row.breaker_closed:
                return ReserveResult(ReserveStatus.DENIED)
            # Si el espaciado ya había pasado al leer, otro worker reservó entre las dos sentencias: otro intervalo.
            wait_seconds = float(row.wait_seconds) or float(self._min_interval_seconds)
            return ReserveResult(ReserveStatus.SPACING, wait_seconds)

    async def record_rate_limited(self, jitter_fraction: float) -> None:
        """Abre el disyuntor `breaker_delay(racha, jitter)` y sube la racha. Afecta a todo el fondo."""
        async with self._engine.begin() as connection:
            row = (await connection.execute(_BUMP_STREAK)).first()
            if row is None:
                return
            delay = breaker_delay(row.previous_streak, jitter_fraction)
            await connection.execute(_OPEN_BREAKER, {"delay_seconds": delay.total_seconds()})

    async def record_success(self) -> None:
        """Una resolución que termina sin `RateLimited` pone la racha a 0."""
        async with self._engine.begin() as connection:
            await connection.execute(_RESET_STREAK)
