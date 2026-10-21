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
- el cliente se va o el servidor cancela: la baja del hub va en el `finally`.

Extensión para S9b (límites y desplazamiento): lo que cierra un stream desde
fuera es una trama final más. El punto natural es una cuarta causa de salida
de `run_event_stream` (`stream_closing {"reason":"superseded",...}`), que el
registro de streams de S9b provocará con un evento por stream, y su alta/baja
va junto a `subscribe`/`unsubscribe` de aquí.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.hub import HubRegistry
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

logger = logging.getLogger(__name__)

EVENT_SCHEMA_VERSION = 1
#: Debe coincidir con el latido que FastAPI inserta en un stream ocioso
#: (`fastapi.sse._PING_INTERVAL`); una prueba lo comprueba.
HEARTBEAT_SECONDS = 15
MAX_STREAM_TTL_SECONDS = 3600.0
REVALIDATION_INTERVAL_SECONDS = 30.0

HELLO = "hello"
REAUTHORIZE_REQUIRED = "reauthorize_required"
STREAM_CLOSING = "stream_closing"


class StreamLiveness(Protocol):
    async def is_alive(self, session_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Si la sesión vive y su dueño conserva el permiso de descargas.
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
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _reauthorize(reason: str) -> StreamFrame:
    return StreamFrame(REAUTHORIZE_REQUIRED, {"reason": reason})


def _server_unavailable() -> StreamFrame:
    return StreamFrame(STREAM_CLOSING, {"reason": "server_unavailable", "retryable": True})


async def run_event_stream(
    *,
    hubs: HubRegistry,
    liveness: StreamLiveness,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    access_token_expires_at: datetime,
    now: Callable[[], datetime] = _utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    revalidation_interval_seconds: float = REVALIDATION_INTERVAL_SECONDS,
    queue_capacity: int = STREAM_QUEUE_CAPACITY,
) -> AsyncIterator[StreamFrame]:
    """`user_id` es el del principal autenticado y nada más (condición de la
    auditoría de S8b): el hub entrega las descargas de ese usuario sin volver a
    comprobar quién pregunta."""
    queue = StreamQueue(queue_capacity)
    started_at = monotonic()
    remaining = (access_token_expires_at - now()).total_seconds()
    ttl_seconds = min(max(remaining, 0.0), MAX_STREAM_TTL_SECONDS)
    token_deadline = started_at + ttl_seconds
    next_revalidation = started_at + revalidation_interval_seconds

    yield StreamFrame(
        HELLO,
        {
            "session_id": str(session_id),
            "server_time": format_timestamp(now()),
            "event_schema_version": EVENT_SCHEMA_VERSION,
            "heartbeat_s": HEARTBEAT_SECONDS,
            "stream_ttl_s": int(ttl_seconds),
        },
    )
    try:
        try:
            await hubs.subscribe(user_id, queue)
        except Exception as exc:
            logger.warning("No se pudo dar de alta el stream de eventos (%s)", type(exc).__name__)
            yield _server_unavailable()
            return
        while True:
            if monotonic() >= token_deadline:
                yield _reauthorize("token_expired")
                return
            if monotonic() >= next_revalidation:
                try:
                    alive = await liveness.is_alive(session_id, user_id)
                except DatabaseUnavailableError:
                    yield _server_unavailable()
                    return
                if not alive:
                    yield _reauthorize("session_invalid")
                    return
                next_revalidation = monotonic() + revalidation_interval_seconds
            if queue.snapshot_wanted:
                try:
                    await hubs.resend_snapshot(user_id, queue)
                except Exception as exc:
                    logger.warning(
                        "No se pudo rehacer la foto de un stream (%s)", type(exc).__name__
                    )
                    yield _server_unavailable()
                    return
            # Sólo lo que había al empezar la pasada: así el plazo del token y la
            # revalidación se miran aunque el hub no pare de entregar.
            for _ in range(len(queue)):
                event = queue.pop()
                if event is None:
                    break
                yield StreamFrame(event.type, event.data)
            wait_seconds = max(0.0, min(token_deadline, next_revalidation) - monotonic())
            try:
                await asyncio.wait_for(queue.wait_for_activity(), timeout=wait_seconds)
            except TimeoutError:
                pass
    finally:
        hubs.unsubscribe(user_id, queue)
