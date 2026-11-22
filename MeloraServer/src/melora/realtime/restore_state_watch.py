"""Escucha de `restore_reconciliation_state` en `api` (M25 P4, ADR-0010 §3.3.1).

Segunda mitad de la defensa `LISTEN`: la migracion 0085 emite
`pg_notify('restore_reconciliation_state', NEW.state)` en cada cambio de estado de
`restore_reconciliation`. Si un proceso `api` en servicio recibe cualquier estado que no sea
`idle`, otra replica ha detectado una restauracion: este proceso **senala la parada**
(`stop_requested`) y deja de escuchar. Quien posee el servidor (`api_entrypoint`) pide entonces
la parada ordenada de Uvicorn y el proceso sale con codigo distinto de cero.

**La correccion NO depende de esto.** La garantia real es la comprobacion de la compuerta al
arrancar (`_prepare` y el `lifespan`). Restaurar con procesos en marcha no esta soportado; esta
defensa solo hace que, si ocurre, el sistema falle cerrado. Por eso:

* perder una notificacion, o perder la conexion `LISTEN`, deja a `api` exactamente como si
  esta pieza no existiera: se reintenta con espera creciente y se registra, nunca se mata el
  servidor por ello;
* las notificaciones emitidas mientras la conexion esta caida no se recuperan (no se relee el
  estado al reconectar): releerlo seria una segunda via que esta defensa no necesita.

La carga util es un estado y nada mas: no hay datos personales en la notificacion ni en el log.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import asyncpg

from melora.platform.config import Settings
from melora.realtime.listener import connect_with_app_role

logger = logging.getLogger(__name__)

RESTORE_STATE_CHANNEL = "restore_reconciliation_state"
IDLE_STATE = "idle"
#: Los estados que la columna admite ademas de `idle`; sirve solo para decidir que se escribe en el log.
_KNOWN_NON_IDLE_STATES = frozenset({"pending", "running", "failed"})

RECONNECT_INITIAL_DELAY_SECONDS = 1.0
RECONNECT_MAX_DELAY_SECONDS = 30.0


class RestoreStateWatcher:
    """Mantiene un `LISTEN` y activa `stop_requested` cuando el estado deja de ser `idle`."""

    def __init__(
        self,
        settings: Settings,
        stop_requested: asyncio.Event,
        *,
        connect: Callable[[Settings], Awaitable[asyncpg.Connection]] = connect_with_app_role,
        initial_delay_seconds: float = RECONNECT_INITIAL_DELAY_SECONDS,
        max_delay_seconds: float = RECONNECT_MAX_DELAY_SECONDS,
    ) -> None:
        self._settings = settings
        self._stop_requested = stop_requested
        self._connect = connect
        self._initial_delay = initial_delay_seconds
        self._max_delay = max_delay_seconds
        self._connection_lost = asyncio.Event()

    async def run(self) -> None:
        """Escucha hasta que se pide la parada o se cancela la tarea."""
        delay = self._initial_delay
        while not self._stop_requested.is_set():
            connection: asyncpg.Connection | None = None
            try:
                connection = await self._connect(self._settings)
                self._connection_lost.clear()
                connection.add_termination_listener(self._on_connection_lost)
                await connection.add_listener(RESTORE_STATE_CHANNEL, self._on_notification)
                delay = self._initial_delay
                await self._connection_lost.wait()
                if not self._stop_requested.is_set():
                    logger.warning("restore.watch.connection_lost; se reintenta en %.0f s", delay)
            except asyncio.CancelledError:
                await _close_quietly(connection)
                raise
            except Exception as exc:  # noqa: BLE001 - el texto puede llevar host o usuario: solo el tipo
                logger.warning(
                    "restore.watch.listen_failed (%s); se reintenta en %.0f s", type(exc).__name__, delay
                )
            await _close_quietly(connection)
            if self._stop_requested.is_set():
                return
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._max_delay)

    def _on_connection_lost(self, _connection: object) -> None:
        self._connection_lost.set()

    def _on_notification(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        if payload == IDLE_STATE:
            return
        # Cualquier valor que no sea `idle` falla cerrado, incluso uno desconocido; el log solo
        # repite el estado si es uno de los conocidos.
        state = payload if payload in _KNOWN_NON_IDLE_STATES else "unrecognized"
        logger.error("restore.watch.state_left_idle (%s); se pide la parada de api", state)
        self._stop_requested.set()
        self._connection_lost.set()


async def _close_quietly(connection: asyncpg.Connection | None) -> None:
    if connection is None or connection.is_closed():
        return
    try:
        await connection.close(timeout=2)
    except Exception as exc:  # noqa: BLE001 - cerrar no debe impedir reintentar ni parar
        logger.debug("restore.watch.close_failed (%s)", type(exc).__name__)
