"""Escucha de `restore_reconciliation_state` en `api` (M25 P4, ADR-0010 §3.3.1).

Segunda mitad de la defensa `LISTEN`: la migracion 0085 emite
`pg_notify('restore_reconciliation_state', NEW.state)` en cada cambio de estado de
`restore_reconciliation`. La notificacion es una **pista, no un hecho**: `NOTIFY` no esta
autenticado (cualquiera con `CONNECT` puede publicar en el canal; `realtime/listener.py` ya lo
dice: quien reciba un aviso debe releer de la base antes de decidir). Al recibir un estado que no
sea `idle`, este proceso relee `restore_reconciliation` con su propia conexion y **senala la
parada** (`stop_requested`) solo si la base confirma que el estado no es `idle`; entonces deja de
escuchar. Quien posee el servidor (`api_entrypoint`) pide la parada ordenada de Uvicorn y el
proceso sale con codigo distinto de cero. Una relectura fallida no es una confirmacion: se
registra y se sigue escuchando, porque pararse por ella reabriria la misma denegacion de servicio.

**La correccion NO depende de esto.** La garantia real es la comprobacion de la compuerta al
arrancar (`_prepare` y el `lifespan`). Restaurar con procesos en marcha no esta soportado; esta
defensa solo hace que, si ocurre, el sistema falle cerrado. Por eso:

* perder una notificacion, o perder la conexion `LISTEN`, deja a `api` exactamente como si
  esta pieza no existiera: se reintenta con espera creciente y se registra, nunca se mata el
  servidor por ello;
* las notificaciones emitidas mientras la conexion esta caida no se recuperan (no se relee el
  estado al reconectar): esa perdida es aceptada porque la compuerta de arranque es la garantia
  real. Releer **al recibir un aviso** es otra cosa y es obligatorio.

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
#: `melora_app` conserva `SELECT` sobre la tabla (0077) y perdio el `UPDATE` (0082): la relectura es
#: autenticada y no amplia ningun privilegio.
_READ_STATE_SQL = "SELECT state FROM restore_reconciliation WHERE id = 1"
_READ_TIMEOUT_SECONDS = 5.0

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
        self._wakeup = asyncio.Event()
        self._recheck_requested = False

    async def run(self) -> None:
        """Escucha hasta que se pide la parada o se cancela la tarea."""
        delay = self._initial_delay
        while not self._stop_requested.is_set():
            connection: asyncpg.Connection | None = None
            try:
                connection = await self._connect(self._settings)
                self._connection_lost.clear()
                self._wakeup.clear()
                self._recheck_requested = False
                connection.add_termination_listener(self._on_connection_lost)
                await connection.add_listener(RESTORE_STATE_CHANNEL, self._on_notification)
                delay = self._initial_delay
                await self._wait_until_confirmed_or_lost(connection)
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

    async def _wait_until_confirmed_or_lost(self, connection: asyncpg.Connection) -> None:
        """Espera a que se pierda la conexion o la base confirme que el estado dejo de ser `idle`."""
        while not self._connection_lost.is_set():
            await self._wakeup.wait()
            self._wakeup.clear()
            if self._connection_lost.is_set() or not self._recheck_requested:
                continue
            # Se baja la bandera antes de leer: un aviso que llegue durante la lectura pide otra.
            self._recheck_requested = False
            state = await self._read_state(connection)
            if state is None or state == IDLE_STATE:
                continue
            logged = state if state in _KNOWN_NON_IDLE_STATES else "unrecognized"
            logger.error("restore.watch.state_left_idle (%s); se pide la parada de api", logged)
            self._stop_requested.set()
            self._connection_lost.set()

    async def _read_state(self, connection: asyncpg.Connection) -> str | None:
        """Estado leido de la base con la conexion del propio vigilante; `None` si no se pudo leer.

        Una lectura fallida no es una confirmacion: no se para nada por ella.
        """
        try:
            state = await connection.fetchval(_READ_STATE_SQL, timeout=_READ_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - el texto puede llevar host o usuario: solo el tipo
            logger.warning("restore.watch.reread_failed (%s); se sigue escuchando", type(exc).__name__)
            return None
        if state is None:
            logger.warning("restore.watch.reread_empty; se sigue escuchando")
        return state

    def _on_connection_lost(self, _connection: object) -> None:
        self._connection_lost.set()
        self._wakeup.set()

    def _on_notification(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        # `NOTIFY` no esta autenticado: cualquier sesion con `CONNECT` (p. ej. `melora_worker`, que
        # ejecuta el descargador contra contenido de Internet) puede publicar aqui lo que quiera.
        # Fallar cerrado ante esa entrada no es prudencia, es un interruptor de apagado remoto
        # para todas las replicas `api`. Por eso el aviso es solo una pista: dispara la relectura
        # de `restore_reconciliation` y quien manda es la base.
        if payload == IDLE_STATE:
            return
        self._recheck_requested = True
        self._wakeup.set()


async def _close_quietly(connection: asyncpg.Connection | None) -> None:
    if connection is None or connection.is_closed():
        return
    try:
        await connection.close(timeout=2)
    except Exception as exc:  # noqa: BLE001 - cerrar no debe impedir reintentar ni parar
        logger.debug("restore.watch.close_failed (%s)", type(exc).__name__)
