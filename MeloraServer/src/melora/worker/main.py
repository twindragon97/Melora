"""Bucle principal del worker.

En M1 no hay cola de jobs que reclamar (eso llega con ADR-0005 en
milestones posteriores): el worker solo comprueba que su esquema coincide
con el del código (ADR-0010 §3.3.2) y late en estado ocioso hasta recibir
una señal de apagado ordenado.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from sqlalchemy.exc import SQLAlchemyError

from melora.data.schema_version import code_head_revision, database_schema_version
from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError, SchemaMismatchError

logger = logging.getLogger(__name__)


async def check_schema_or_raise(settings: Settings) -> None:
    """Compara la versión de esquema de la base con la cabeza del código.

    Falla ruidosamente si no coinciden o si la base todavía no está
    migrada: el worker nunca opera contra un esquema desconocido
    (ADR-0010 §3.3.2).
    """
    expected = code_head_revision()
    try:
        actual = await database_schema_version(settings)
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(str(exc)) from exc

    if actual != expected:
        raise SchemaMismatchError(
            "Esquema de base de datos desalineado: el código espera la "
            f"revisión {expected!r}, la base de datos tiene {actual!r}. "
            "El worker no arranca contra un esquema desconocido."
        )
    logger.info("Esquema verificado: %s", actual)


def _register_shutdown_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    """Registra SIGINT/SIGTERM para un apagado ordenado.

    `loop.add_signal_handler` no está soportado en el bucle de eventos de
    Windows [ADR-0010 §5: el despliegue nativo en Windows no está soportado
    en v1, solo en contenedor]; en ese caso se usa `signal.signal` como
    alternativa para poder seguir probando `melora worker` localmente.

    Con el alternativo, `stop_event.set()` se llama desde el manejador de la
    señal, pero el bucle de `run()` sigue dormido en `asyncio.wait_for` hasta
    que ese `wait_for` se reevalúa: el apagado puede tardar hasta
    `worker_heartbeat_interval_seconds`, no colgarse. Es un retraso, no un
    cuelgue, y solo afecta a la ejecución nativa en Windows, que ADR-0010 no
    soporta como forma de despliegue.
    """
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_args: stop_event.set())


async def run(settings: Settings) -> None:
    """Comprueba el esquema y entra en el bucle de latido hasta el apagado."""
    await check_schema_or_raise(settings)

    stop_event = asyncio.Event()
    _register_shutdown_handlers(asyncio.get_running_loop(), stop_event)

    logger.info("Worker listo: sin cola de jobs en M1, late en estado ocioso")
    try:
        while not stop_event.is_set():
            logger.info("heartbeat: ocioso (M1 no tiene cola de jobs que reclamar)")
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=settings.worker_heartbeat_interval_seconds
                )
            except TimeoutError:
                pass
    finally:
        logger.info("Apagado ordenado completo")
