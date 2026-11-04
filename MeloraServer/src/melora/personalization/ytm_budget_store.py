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
#: Capacidad del cubo común. Con el subcubo de loved (5) la ráfaga de la instancia suma 20, el tope de ADR-0014.
YTM_BACKGROUND_CAPACITY = 15
#: Capacidad del subcubo de loved: su valor por defecto en la migración 0048.
YTM_BACKGROUND_LOVED_CAPACITY = 5
YTM_BACKGROUND_MIN_INTERVAL_SECONDS = 5
#: Parte del tope reservada a loved (ADR-0037 §4). La suma de los dos cubos sigue siendo el tope de ADR-0014.
LOVED_BULK_RESOLUTION_MIN_SHARE = 0.25
#: Un sello de demanda caduca solo a los 2 min: un runner caído no bloquea los mixes.
DEMAND_STAMP_TTL_SECONDS = 120


class ResolutionClass(StrEnum):
    """Quién pide la unidad. Los dos `loved_*` son las de `_LOVED_RESOLUTION_CLASSES` de la migración 0048."""

    MIX = "mix"
    LOVED_INCREMENTAL = "loved_incremental"
    LOVED_BULK = "loved_bulk"


def split_resolutions_per_hour(resolutions_per_hour: float, loved_share: float) -> tuple[float, float]:
    """Reparte el tope en (cubo común, subcubo de loved); la suma es exactamente el tope."""
    loved = resolutions_per_hour * loved_share
    return resolutions_per_hour - loved, loved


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


# Fichas de cada cubo rellenadas hasta `now()` (con los valores antiguos de la fila).
# `GREATEST(0, ...)`: bajo READ COMMITTED una transacción con `now()` anterior puede ganar el bloqueo después de otra
# y ver `refilled_at` en su futuro; un tiempo negativo restaría fichas y saltaría el CHECK de `loved_tokens`.
_COMMON_NOW = (
    "LEAST(:capacity, tokens + :rate_per_second * GREATEST(0, EXTRACT(EPOCH FROM (now() - refilled_at))))"
)
_LOVED_NOW = (
    "LEAST(:loved_capacity, loved_tokens + :loved_rate_per_second "
    "* GREATEST(0, EXTRACT(EPOCH FROM (now() - loved_refilled_at))))"
)
_INCREMENTAL_DEMAND = "COALESCE(loved_incremental_demand_until > now(), false)"
_ANY_LOVED_DEMAND = (
    "(COALESCE(loved_incremental_demand_until > now(), false) OR COALESCE(loved_bulk_demand_until > now(), false))"
)
# Gasta del subcubo: loved siempre que tenga ficha (si no, del común); mix sólo cuando el común está vacío
# y ninguna clase loved tiene demanda vigente.
_SPENDS_LOVED_BUCKET = (
    f"(CASE WHEN :is_loved THEN {_LOVED_NOW} >= 1 "
    f"ELSE {_COMMON_NOW} < 1 AND {_LOVED_NOW} >= 1 AND NOT {_ANY_LOVED_DEMAND} END)"
)
# Hay una unidad que esta clase puede gastar. `mix` no reserva nada mientras loved_incremental tenga demanda.
_CAN_SPEND = f"(({_SPENDS_LOVED_BUCKET} OR {_COMMON_NOW} >= 1) AND (:is_loved OR NOT {_INCREMENTAL_DEMAND}))"

# Espaciado: `refilled_at` es la única «última reserva» de la instancia y se reescribe en toda reserva concedida,
# sea cual sea el cubo gastado; la guarda `refilled_at <= now() - intervalo` va en la misma sentencia (atómica).
# Para no perder ni regalar fichas al mover esa marca, cada reserva concedida rellena **los dos** cubos hasta
# `now()` (`refilled_at` y `loved_refilled_at` pasan a `now()` a la vez) y luego cobra una ficha de uno. Una
# reserva rechazada no escribe nada. Las expresiones de SET usan los valores antiguos de la fila, sin subconsulta
# (una autounión leería una instantánea vieja bajo concurrencia).
_RESERVE = text(
    "UPDATE ytm_background_budget "
    f"SET tokens = {_COMMON_NOW} - (CASE WHEN {_SPENDS_LOVED_BUCKET} THEN 0 ELSE 1 END), "
    f"loved_tokens = {_LOVED_NOW} - (CASE WHEN {_SPENDS_LOVED_BUCKET} THEN 1 ELSE 0 END), "
    "refilled_at = now(), loved_refilled_at = now() "
    "WHERE id = 1 "
    f"AND {_CAN_SPEND} "
    "AND (breaker_open_until IS NULL OR breaker_open_until <= now()) "
    "AND refilled_at <= now() - make_interval(secs => :min_interval_seconds) "
    "RETURNING id"
)
# Sólo diagnóstico de una reserva no concedida; no escribe.
_EXPLAIN_DENIAL = text(
    f"SELECT {_CAN_SPEND} AS has_token, "
    "(breaker_open_until IS NULL OR breaker_open_until <= now()) AS breaker_closed, "
    "GREATEST(0, CAST(:min_interval_seconds AS double precision) - EXTRACT(EPOCH FROM (now() - refilled_at))) "
    "AS wait_seconds "
    "FROM ytm_background_budget WHERE id = 1"
)
_RENEW_INCREMENTAL_DEMAND = text(
    "UPDATE ytm_background_budget "
    "SET loved_incremental_demand_until = now() + make_interval(secs => :ttl_seconds) WHERE id = 1"
)
_RENEW_BULK_DEMAND = text(
    "UPDATE ytm_background_budget "
    "SET loved_bulk_demand_until = now() + make_interval(secs => :ttl_seconds) WHERE id = 1"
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
        loved_capacity: int = YTM_BACKGROUND_LOVED_CAPACITY,
        loved_share: float = LOVED_BULK_RESOLUTION_MIN_SHARE,
        min_interval_seconds: int = YTM_BACKGROUND_MIN_INTERVAL_SECONDS,
    ) -> None:
        self._engine = engine
        common_per_hour, loved_per_hour = split_resolutions_per_hour(resolutions_per_hour, loved_share)
        self._rate_per_second = common_per_hour / 3600
        self._loved_rate_per_second = loved_per_hour / 3600
        self._capacity = capacity
        self._loved_capacity = loved_capacity
        self._min_interval_seconds = min_interval_seconds

    async def try_reserve(self, *, klass: ResolutionClass) -> ReserveResult:
        """Cobra una unidad antes de llamar al proveedor (una llamada que falla también la consume).

        `loved_*` gasta primero del subcubo y luego del común; `mix` gasta del común y sólo del subcubo si no hay
        demanda de loved vigente, y no reserva nada mientras `loved_incremental` tenga demanda (ADR-0037 §4).

        La reserva es una sola sentencia atómica. Si no se concede, una lectura posterior sólo **explica** por qué:
        `DENIED` si no hay unidad, el disyuntor está abierto o la fila `id = 1` no existe (no lanza), y `SPACING`
        con los segundos que faltan si lo único que impide la reserva es el espaciado mínimo.
        """
        params = {
            "capacity": self._capacity,
            "rate_per_second": self._rate_per_second,
            "loved_capacity": self._loved_capacity,
            "loved_rate_per_second": self._loved_rate_per_second,
            "is_loved": klass is not ResolutionClass.MIX,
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

    async def renew_loved_demand(self, klass: ResolutionClass) -> None:
        """Sella la demanda de una clase loved hasta `now() + 2 min`; caduca sola si nadie la renueva."""
        if klass is ResolutionClass.MIX:
            raise ValueError("mix no tiene sello de demanda")
        statement = _RENEW_INCREMENTAL_DEMAND if klass is ResolutionClass.LOVED_INCREMENTAL else _RENEW_BULK_DEMAND
        async with self._engine.begin() as connection:
            await connection.execute(statement, {"ttl_seconds": DEMAND_STAMP_TTL_SECONDS})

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
