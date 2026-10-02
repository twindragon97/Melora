"""Bucle principal del worker.

En M1 no hay cola de jobs que reclamar (eso llega con ADR-0005 en
milestones posteriores): el worker comprueba que su esquema coincide con el
del código (ADR-0010 §3.3.2) y late en estado ocioso hasta recibir una señal
de apagado ordenado. Entre latidos ejecuta el mantenimiento periódico: hoy, la
purga por retención de la auditoría (ADR-0006 §13.5), que corre aquí y no en
`api` porque `audit_purge_expired_batch` está concedida solo a `melora_worker`
(ADR-0004 §7.1).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import signal
import time
from collections.abc import Awaitable, Callable

from sqlalchemy.exc import SQLAlchemyError

from melora.audit.retention import PurgeResult, purge_expired_entries
from melora.data.engine import create_worker_engine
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


async def _run_purge_without_dying(purge: Callable[[], Awaitable[PurgeResult]]) -> None:
    """Ejecuta una purga y, si falla, lo registra y deja vivo al worker.

    Un mantenimiento roto no puede tumbar al proceso: un worker caído deja de
    hacer también todo lo que se le encargue después. Pero tampoco se traga en
    silencio: se registra en `ERROR` con la traza **en cada intento fallido**,
    no una vez, de modo que una purga que lleva un mes rota se vea en el log
    cada hora. El fallo no se reintenta antes de tiempo: el siguiente intento
    es el del intervalo normal.

    Se captura `Exception`, no `BaseException`: `CancelledError` y las señales
    de salida tienen que seguir propagándose para que el apagado funcione.
    """
    try:
        result = await purge()
    except Exception:
        logger.exception(
            "La purga de retención de la auditoría ha fallado; "
            "se reintentará en el siguiente intervalo"
        )
        return
    if result.deleted_count > 0:
        logger.info("Purga de retención de la auditoría: %d entradas borradas", result.deleted_count)


async def run_idle_loop(
    stop_event: asyncio.Event,
    *,
    heartbeat_interval_seconds: float,
    purge_interval_seconds: float,
    purge: Callable[[], Awaitable[PurgeResult]],
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Late hasta que `stop_event` se activa, purgando cada `purge_interval_seconds`.

    La purga se comprueba una vez por latido, no con un temporizador propio:
    así hay una sola espera en el bucle (la de `stop_event`, que es lo que
    mantiene el apagado inmediato) y el intervalo efectivo se redondea al
    múltiplo de latido siguiente, una imprecisión irrelevante para una
    retención medida en años. La primera purga corre en el primer latido, para
    que un worker reiniciado con frecuencia no la posponga indefinidamente.

    `monotonic` se inyecta para poder probar el calendario sin dormir.
    """
    next_purge_at = monotonic()
    while not stop_event.is_set():
        logger.info("heartbeat: ocioso (M1 no tiene cola de jobs que reclamar)")

        now = monotonic()
        if now >= next_purge_at:
            await _run_purge_without_dying(purge)
            next_purge_at = now + purge_interval_seconds

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=heartbeat_interval_seconds)
        except TimeoutError:
            pass


async def run(settings: Settings) -> None:
    """Comprueba el esquema y entra en el bucle de latido hasta el apagado."""
    await check_schema_or_raise(settings)

    stop_event = asyncio.Event()
    _register_shutdown_handlers(asyncio.get_running_loop(), stop_event)

    engine = create_worker_engine(settings)
    logger.info("Worker listo: sin cola de jobs en M1, late en estado ocioso y purga la auditoría")
    try:
        await run_idle_loop(
            stop_event,
            heartbeat_interval_seconds=settings.worker_heartbeat_interval_seconds,
            purge_interval_seconds=settings.audit_purge_interval_seconds,
            purge=functools.partial(purge_expired_entries, engine),
        )
    finally:
        await engine.dispose()
        logger.info("Apagado ordenado completo")
