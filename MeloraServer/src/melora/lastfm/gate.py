"""Puerta y disyuntor de Last.fm.

Un solo estado por instancia (`lastfm_instance_state`) que `api` y worker leen antes de llamar y
escriben sólo ante 26, 29, 10 y 13. Los predicados no miran el reloj: un `rate_limited_until` ya
vencido sigue siendo un disyuntor cerrado, y sólo la sonda lo pone a `NULL`. Vencer sólo da
derecho a sondear.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from melora.providers.lastfm_client import LastFmError

logger = logging.getLogger(__name__)

#: Códigos de Last.fm que escriben el estado.
CODE_INVALID_KEY = 10
CODE_BAD_SIGNATURE = 13
CODE_SUSPENDED = 26
CODE_RATE_LIMIT = 29

#: Jitter máximo sobre la espera del disyuntor (+20 %).
MAX_JITTER_FRACTION = 0.2
#: Cadencia de la sonda única mientras la clave necesita Pro: cuatro llamadas al día.
PRO_PROBE_CADENCE_SECONDS = 6 * 3600.0
#: Evita desbordar `2 ** n` con contadores absurdos; con base >= 1 s el tope de 24 h se alcanza mucho antes.
_MAX_DOUBLINGS = 30


class StopReason(StrEnum):
    #: 26. Sólo se levanta con `melora lastfm clear-stop`.
    SUSPENDED = "suspended"
    #: 10. El arranque la limpia: el arreglo es cambiar el entorno y reiniciar.
    INVALID_KEY = "invalid_key"
    #: 13 confirmado por la sonda del worker o por el Test de la API (`record_signature_stop`);
    #: un 13 suelto de auth no basta. Igual que `INVALID_KEY`.
    BAD_SIGNATURE = "bad_signature"


#: Lo que el arranque limpia. Nunca `SUSPENDED`.
STARTUP_CLEARED_REASONS = (StopReason.INVALID_KEY, StopReason.BAD_SIGNATURE)


@dataclass(frozen=True, slots=True)
class GateState:
    stop_reason: StopReason | None
    rate_limited_until: datetime | None
    consecutive_rate_limits: int
    #: Instante del 33 ("la clave necesita Pro"); `NULL` sin aviso. No es una parada ni un disyuntor.
    pro_required_since: datetime | None = None
    pro_probe_due_at: datetime | None = None
    love_reconcile_requested_at: datetime | None = None

    @property
    def pro_required(self) -> bool:
        return self.pro_required_since is not None

    @property
    def reads_allowed(self) -> bool:
        """Las lecturas a Last.fm. Sólo ellas miran `pro_required`: scrobble y now playing siguen."""
        return not self.pro_required

    @property
    def is_stopped(self) -> bool:
        return self.stop_reason is not None

    @property
    def breaker_open(self) -> bool:
        """`rate_limited_until IS NOT NULL`, sin comparar con el reloj."""
        return self.rate_limited_until is not None

    @property
    def auth_allowed(self) -> bool:
        """Auth falla con parada; con disyuntor pasa."""
        return not self.is_stopped

    @property
    def now_playing_allowed(self) -> bool:
        return not self.is_stopped and not self.breaker_open

    @property
    def worker_sends_allowed(self) -> bool:
        return not self.is_stopped and not self.breaker_open


class ProbeResult(StrEnum):
    #: Otra sonda tiene la reserva, el plazo no ha vencido, o hay parada: no se llamó.
    NOT_DUE = "not_due"
    #: `ok`: disyuntor cerrado del todo.
    REOPENED = "reopened"
    #: 29: espera doble.
    RATE_LIMITED = "rate_limited"
    #: 26, 10 o 13: parada. El disyuntor queda como estaba.
    STOPPED = "stopped"
    #: Cualquier otro (`NOT_SENT`, 5xx, 8, 11...): sigue cerrado sin doblar la espera.
    STILL_CLOSED = "still_closed"


def rate_limit_wait_seconds(
    consecutive_rate_limits: int, *, base_seconds: float, max_seconds: float, jitter_fraction: float
) -> float:
    """`min(tope, base * 2^(n-1))` con jitter de hasta +20 %; `n` es el contador ya incrementado."""
    doublings = min(max(consecutive_rate_limits - 1, 0), _MAX_DOUBLINGS)
    capped = min(max_seconds, base_seconds * 2**doublings)
    return capped * (1 + min(max(jitter_fraction, 0.0), MAX_JITTER_FRACTION))


def stop_reason_for(error: LastFmError) -> StopReason | None:
    """Parada que provoca un error de Last.fm, o `None` si no provoca ninguna."""
    if error.error_code == CODE_SUSPENDED:
        return StopReason.SUSPENDED
    if error.error_code == CODE_INVALID_KEY:
        return StopReason.INVALID_KEY
    if error.error_code == CODE_BAD_SIGNATURE:
        return StopReason.BAD_SIGNATURE
    return None


class GateStore(Protocol):
    async def read_state(self) -> GateState: ...

    async def record_stop(self, reason: StopReason) -> None:
        """Escribe la parada; no degrada `suspended` a otra razón."""

    async def record_rate_limit(self, wait_for: Callable[[int], float]) -> None:
        """Contador + 1 y `rate_limited_until = GREATEST(existente, now() + wait_for(contador nuevo))`."""

    async def reserve_probe(self, wait_for: Callable[[int], float]) -> bool:
        """Mueve el plazo sólo si `rate_limited_until <= now()`; `True` si esta llamada lo movió."""

    async def close_breaker(self) -> None:
        """`rate_limited_until = NULL` y contador a 0."""

    async def clear_stops(self, reasons: tuple[StopReason, ...]) -> bool:
        """Levanta la parada si su razón es una de `reasons`. `True` si levantó algo."""

    async def record_pro_required(self, cadence_seconds: float) -> bool:
        """Marca el aviso sólo si no estaba puesto. `True` si esta llamada hizo la transición."""

    async def reserve_pro_probe(self, cadence_seconds: float) -> bool:
        """Mueve `pro_probe_due_at` sólo si hay aviso y ya venció. `True` si esta llamada lo movió."""

    async def clear_pro_required(self) -> bool:
        """Quita el aviso, pide la reconciliación y libera la cola de love. `True` si había aviso."""

    async def request_love_reconcile(self) -> None:
        """Pone la marca de reconciliación a `now()`."""

    async def consume_love_reconcile(self, requested_at: datetime) -> bool:
        """Pone la marca a `NULL` sólo si sigue valiendo `requested_at`. `True` si la consumió."""


class LastFmGate:
    def __init__(
        self,
        store: GateStore,
        *,
        base_seconds: float,
        max_seconds: float,
        jitter: Callable[[], float] = lambda: random.uniform(0.0, MAX_JITTER_FRACTION),
        pro_probe_cadence_seconds: float = PRO_PROBE_CADENCE_SECONDS,
    ) -> None:
        self._pro_probe_cadence_seconds = pro_probe_cadence_seconds
        self._store = store
        self._base_seconds = base_seconds
        self._max_seconds = max_seconds
        self._jitter = jitter

    async def state(self) -> GateState:
        return await self._store.read_state()

    async def record_auth_failure(self, error: LastFmError) -> None:
        """Registra un fallo de auth fuera de la sonda: 29 abre, 26/10 paran. Un 13 solo no para."""
        if error.error_code == CODE_RATE_LIMIT:
            await self._store.record_rate_limit(self._wait_for)
            return
        if error.error_code == CODE_BAD_SIGNATURE:
            return
        reason = stop_reason_for(error)
        if reason is not None:
            await self._store.record_stop(reason)

    async def record_signature_stop(self) -> None:
        """Parada `bad_signature`: solo tras una confirmación del 13: la sonda del worker o el
        Test de proveedores de la API.

        Asimetría deliberada: `auth.getToken` desde `link_service` ignora un 13 suelto
        (`record_auth_failure`), mientras que desde el Test del administrador ese mismo 13 sí para, porque
        el Test es una petición explícita de verificar la firma y el 13 con `getToken` es la misma
        confirmación que la sonda.
        """
        await self._store.record_stop(StopReason.BAD_SIGNATURE)

    async def probe(self, call: Callable[[], Awaitable[object]]) -> ProbeResult:
        """Sonda del worker (`auth.getToken`). Sólo llama quien consigue la reserva."""
        state = await self._store.read_state()
        if state.is_stopped or not state.breaker_open:
            return ProbeResult.NOT_DUE
        if not await self._store.reserve_probe(self._wait_for):
            return ProbeResult.NOT_DUE
        try:
            await call()
        except LastFmError as error:
            return await self._settle_probe_failure(error)
        await self._store.close_breaker()
        return ProbeResult.REOPENED

    async def record_pro_required(self) -> bool:
        """Un 33 en una lectura. Sólo quien hace la transición escribe el log: una vez por episodio."""
        transitioned = await self._store.record_pro_required(self._pro_probe_wait())
        if transitioned:
            logger.warning("lastfm.pro_required.detected")
        return transitioned

    async def reserve_pro_probe(self) -> bool:
        """Sólo llama a la sonda quien consigue la reserva; ni un reinicio ni dos procesos la multiplican."""
        return await self._store.reserve_pro_probe(self._pro_probe_wait())

    async def clear_pro_required(self) -> bool:
        """La sonda o el Test vieron una lectura buena: quita el aviso y pide la reconciliación."""
        cleared = await self._store.clear_pro_required()
        if cleared:
            logger.warning("lastfm.pro_required.cleared")
        return cleared

    async def consume_love_reconcile(self, requested_at: datetime) -> bool:
        """Termina una pasada de reconciliación: consume la marca sólo si nadie la repuso durante la pasada."""
        return await self._store.consume_love_reconcile(requested_at)

    async def request_love_reconcile(self) -> None:
        """Pide una pasada de reconciliación de likes hacia Last.fm."""
        await self._store.request_love_reconcile()

    async def clear_startup_stops(self) -> bool:
        """Arranque de `api` y worker: limpia `invalid_key` y `bad_signature`, nunca `suspended`."""
        return await self._store.clear_stops(STARTUP_CLEARED_REASONS)

    async def clear_suspended(self) -> bool:
        """`melora lastfm clear-stop`: sólo actúa con `suspended`."""
        return await self._store.clear_stops((StopReason.SUSPENDED,))

    async def _settle_probe_failure(self, error: LastFmError) -> ProbeResult:
        if error.error_code == CODE_RATE_LIMIT:
            await self._store.record_rate_limit(self._wait_for)
            return ProbeResult.RATE_LIMITED
        reason = stop_reason_for(error)
        if reason is not None:
            await self._store.record_stop(reason)
            return ProbeResult.STOPPED
        return ProbeResult.STILL_CLOSED

    def _pro_probe_wait(self) -> float:
        return self._pro_probe_cadence_seconds * (1 + self._jitter())

    def _wait_for(self, consecutive_rate_limits: int) -> float:
        return rate_limit_wait_seconds(
            consecutive_rate_limits,
            base_seconds=self._base_seconds,
            max_seconds=self._max_seconds,
            jitter_fraction=self._jitter(),
        )
