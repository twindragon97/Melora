"""Núcleo del stream `GET /api/v1/events` (M19 S9a, spec m19 §1.6 y §2).

Sin HTTP ni SQL: la ruta (`interfaces/http/routes/events.py`) lo convierte en
bloques SSE y la vivacidad de la sesión se inyecta (`StreamLiveness`). Así los
plazos se prueban con relojes falsos y esperas de milisegundos.

Orden: `hello`, la `downloads.snapshot` que entrega el hub al darse de alta,
los eventos del hub. Termina por sí mismo en cuatro casos, siempre con una
trama final y sin pasar por la cola:

- el access token caduca (tope `MAX_STREAM_TTL_SECONDS`): `reauthorize_required
  {"reason":"token_expired"}`;
- la revalidación periódica por `session_id` dice que la sesión o el permiso de
  descargas ya no valen: `reauthorize_required {"reason":"session_invalid"}`;
- la base no responde (al revalidar o al leer la foto): `stream_closing
  {"reason":"server_unavailable","retryable":true}`;
- el servidor se apaga (`shutdown`): `stream_closing` igual que con la base caída;
- el cliente se va o el servidor cancela: la baja del hub va en el `finally`.

S9b: los plazos (token, revalidación) y el desplazamiento por otro stream de la
misma sesión (`stream_closing {"reason":"superseded","retryable":false}`) los
gobierna `supervise_event_stream` con tareas propias, no el generador: ver su
docstring. `run_event_stream` sólo produce las tramas de datos.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.frame_channel import FrameChannel
from melora.realtime.hub import HubRegistry
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

logger = logging.getLogger(__name__)

EVENT_SCHEMA_VERSION = 1
#: Debe coincidir con el latido que FastAPI inserta en un stream ocioso
#: (`fastapi.sse._PING_INTERVAL`); una prueba lo comprueba.
HEARTBEAT_SECONDS = 15
MAX_STREAM_TTL_SECONDS = 3600.0
REVALIDATION_INTERVAL_SECONDS = 30.0
#: Con menos vida que esto el token caduca antes de que la foto sirva de algo.
MIN_TTL_FOR_SNAPSHOT_SECONDS = 5.0

HELLO = "hello"
REAUTHORIZE_REQUIRED = "reauthorize_required"
STREAM_CLOSING = "stream_closing"


class StreamLiveness(Protocol):
    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        """Si la sesión vive y el permiso de descargas efectivo sigue igual que
        al admitir el stream (`can_see_downloads`). Si cambió, no vive: el
        cliente reconecta y el stream nuevo nace con el valor actual.
        Una base que no responde levanta `DatabaseUnavailableError`."""


@dataclass(frozen=True, slots=True)
class StreamFrame:
    type: str
    data: dict[str, object]


def format_timestamp(moment: datetime) -> str:
    """UTC con milisegundos y `Z`, como el ejemplo del spec (`…18:00:00.250Z`)."""
    utc = moment.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def envelope_json(frame: StreamFrame, moment: datetime) -> str:
    """El `data:` de un evento: compacto y en **una** línea (spec §2, tamaño)."""
    return json.dumps(
        {
            "v": EVENT_SCHEMA_VERSION,
            "type": frame.type,
            "ts": format_timestamp(moment),
            "data": frame.data,
        },
        separators=(",", ":"),
        # Sin escapar los no ASCII: `\uXXXX` infla 6-12 unidades por carácter frente
        # al tope del cliente (R12-M1). CR y LF siguen escapados por JSON.
        ensure_ascii=False,
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _reauthorize(reason: str) -> StreamFrame:
    return StreamFrame(REAUTHORIZE_REQUIRED, {"reason": reason})


def _server_unavailable() -> StreamFrame:
    return StreamFrame(STREAM_CLOSING, {"reason": "server_unavailable", "retryable": True})


def _superseded() -> StreamFrame:
    return StreamFrame(STREAM_CLOSING, {"reason": "superseded", "retryable": False})


async def run_event_stream(
    *,
    hubs: HubRegistry,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    stream_ttl_seconds: float,
    now: Callable[[], datetime] = _utc_now,
    queue_capacity: int = STREAM_QUEUE_CAPACITY,
    min_ttl_for_snapshot_seconds: float = MIN_TTL_FOR_SNAPSHOT_SECONDS,
) -> AsyncIterator[StreamFrame]:
    """Las tramas de datos: `hello`, la foto y los eventos del hub. No mira
    plazos (los gobierna `supervise_event_stream`).

    `user_id` es el del principal autenticado y nada más (condición de la
    auditoría de S8b): el hub entrega las descargas de ese usuario sin volver a
    comprobar quién pregunta."""
    queue = StreamQueue(queue_capacity)
    yield StreamFrame(
        HELLO,
        {
            "session_id": str(session_id),
            "server_time": format_timestamp(now()),
            "event_schema_version": EVENT_SCHEMA_VERSION,
            "heartbeat_s": HEARTBEAT_SECONDS,
            "stream_ttl_s": int(stream_ttl_seconds),
        },
    )
    if stream_ttl_seconds < min_ttl_for_snapshot_seconds:
        # Queda menos vida que el margen: no se paga la foto (R12-B2, R13-B1). El vigilante cierra con
        # `token_expired`; aquí sólo se espera a que lo cancelen.
        await asyncio.Event().wait()
    try:
        try:
            await hubs.subscribe(user_id, queue, session_id=session_id)
        except Exception as exc:
            logger.warning("No se pudo dar de alta el stream de eventos (%s)", type(exc).__name__)
            yield _server_unavailable()
            return
        while True:
            if queue.snapshot_wanted:
                try:
                    resent = await hubs.resend_snapshot(user_id, queue)
                except Exception as exc:
                    logger.warning(
                        "No se pudo rehacer la foto de un stream (%s)", type(exc).__name__
                    )
                    yield _server_unavailable()
                    return
                if not resent:
                    # Sin hub (apagado): `wait_for_activity` no cede mientras la
                    # foto siga pedida, y esto sería un bucle activo (R12-M2).
                    logger.info("Stream sin hub al pedir la foto; se cierra")
                    yield _server_unavailable()
                    return
            for _ in range(len(queue)):
                event = queue.pop()
                if event is None:
                    break
                yield StreamFrame(event.type, event.data)
            await queue.wait_for_activity()
    finally:
        hubs.unsubscribe(user_id, queue)


async def _watch_deadlines(
    *,
    liveness: StreamLiveness,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    can_see_downloads: bool,
    superseded: asyncio.Event,
    shutdown: asyncio.Event,
    account_closed: asyncio.Event,
    token_deadline: float,
    revalidation_interval_seconds: float,
    monotonic: Callable[[], float],
) -> StreamFrame:
    """Espera a lo que cierra el stream y devuelve su trama final: desplazado
    por otro de la misma sesión, servidor que se apaga, token caducado, sesión
    que ya no vale o base (u otro fallo al revalidar) caída."""
    next_revalidation = monotonic() + revalidation_interval_seconds
    while True:
        if shutdown.is_set():
            return _server_unavailable()
        if superseded.is_set():
            return _superseded()
        if account_closed.is_set():
            # El cliente instalado sólo conoce `token_expired` y `session_invalid`; este último le
            # hace reautenticar, y es la base quien dice si la cuenta o la sesión siguen valiendo.
            return _reauthorize("session_invalid")
        if monotonic() >= token_deadline:
            return _reauthorize("token_expired")
        if monotonic() >= next_revalidation:
            try:
                alive = await liveness.is_alive(
                    session_id, user_id, can_see_downloads=can_see_downloads
                )
            except DatabaseUnavailableError:
                return _server_unavailable()
            except Exception as exc:
                logger.warning(
                    "Fallo inesperado al revalidar un stream (%s)", type(exc).__name__
                )
                return _server_unavailable()
            if not alive:
                return _reauthorize("session_invalid")
            next_revalidation = monotonic() + revalidation_interval_seconds
        wait_seconds = max(0.0, min(token_deadline, next_revalidation) - monotonic())
        await _wait_for_any(superseded, shutdown, account_closed, timeout=wait_seconds)


async def _wait_for_any(*events: asyncio.Event, timeout: float) -> None:
    waiters = [asyncio.create_task(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)


async def supervise_event_stream(
    *,
    hubs: HubRegistry,
    liveness: StreamLiveness,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    can_see_downloads: bool,
    access_token_expires_at: datetime,
    superseded: asyncio.Event | None = None,
    shutdown: asyncio.Event | None = None,
    account_closed: asyncio.Event | None = None,
    now: Callable[[], datetime] = _utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    revalidation_interval_seconds: float = REVALIDATION_INTERVAL_SECONDS,
    queue_capacity: int = STREAM_QUEUE_CAPACITY,
    min_ttl_for_snapshot_seconds: float = MIN_TTL_FOR_SNAPSHOT_SECONDS,
) -> AsyncIterator[StreamFrame]:
    """El stream completo con su ciclo de vida **independiente de quien lee**.

    Un cliente que deja de leer deja el generador parado en su `yield`, y desde
    ahí no se puede cerrar nada. Por eso los datos los produce una tarea propia
    (`run_event_stream`) y los plazos los vigila otra: al vencer uno, se cancela
    la productora (su `finally` da de baja del hub), se cierra el buzón con la
    trama final, lea o no lea el cliente.

    `shutdown` es el apagado del servidor: una causa más del gobernador, con
    `stream_closing {"reason":"server_unavailable","retryable":true}`."""
    remaining = (access_token_expires_at - now()).total_seconds()
    ttl_seconds = min(max(remaining, 0.0), MAX_STREAM_TTL_SECONDS)
    channel: FrameChannel[StreamFrame] = FrameChannel()

    async def produce() -> None:
        async with aclosing(
            run_event_stream(
                hubs=hubs,
                user_id=user_id,
                session_id=session_id,
                stream_ttl_seconds=ttl_seconds,
                now=now,
                queue_capacity=queue_capacity,
                min_ttl_for_snapshot_seconds=min_ttl_for_snapshot_seconds,
            )
        ) as frames:
            while True:
                await channel.wait_until_wanted()
                frame = await anext(frames, None)
                if frame is None:
                    return
                await channel.put(frame)

    producer = asyncio.create_task(produce())
    watcher = asyncio.create_task(
        _watch_deadlines(
            liveness=liveness,
            user_id=user_id,
            session_id=session_id,
            can_see_downloads=can_see_downloads,
            superseded=superseded or asyncio.Event(),
            shutdown=shutdown or asyncio.Event(),
            account_closed=account_closed or asyncio.Event(),
            token_deadline=monotonic() + ttl_seconds,
            revalidation_interval_seconds=revalidation_interval_seconds,
            monotonic=monotonic,
        )
    )

    async def govern() -> None:
        final: StreamFrame | None = None
        await asyncio.wait({producer, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if watcher.done() and not watcher.cancelled():
            final = watcher.result() if watcher.exception() is None else _server_unavailable()
        elif producer.done() and not producer.cancelled() and producer.exception() is not None:
            final = _server_unavailable()
        watcher.cancel()
        producer.cancel()
        await asyncio.gather(producer, watcher, return_exceptions=True)
        await channel.close_with(final)

    governor = asyncio.create_task(govern())
    try:
        while (frame := await channel.get()) is not None:
            yield frame
    finally:
        governor.cancel()
        producer.cancel()
        watcher.cancel()
        await asyncio.gather(governor, producer, watcher, return_exceptions=True)
