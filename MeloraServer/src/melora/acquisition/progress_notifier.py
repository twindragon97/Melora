"""Aviso de progreso del worker por `pg_notify` (M19 S5, spec §1.3).

Un `ProgressNotifier` vive lo que dura **un intento** de un job: su `seq`
empieza en 1 y se reinicia en el siguiente intento. Cada aviso lleva un `seq`
nuevo, y eso incluye los cambios de fase: si la fase cambiara sin `seq` nuevo,
quien escucha descartaría el aviso por viejo y se quedaría con la fase anterior
(re-revisión RR-M5).

Seguridad (auditoría RA-H2/A-H3): `LISTEN` no tiene control de privilegios, así
que cualquiera con `CONNECT` oye el canal. El payload lleva sólo el job, el
intento, el contador, los bytes y la fase; ningún dato de usuario ni nada que
lo deduzca.

El aviso es accesorio: un fallo se registra (una línea por job y minuto, sin
el payload ni el texto de la excepción, que en SQLAlchemy lo incluye) y nunca
interrumpe la descarga.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Awaitable, Callable

from melora.acquisition.models import JobPhase

logger = logging.getLogger(__name__)

PROGRESS_CHANNEL = "melora_progress"
MAX_PAYLOAD_BYTES = 300
_FAILURE_LOG_INTERVAL_SECONDS = 60.0


def build_progress_payload(
    *,
    job_id: uuid.UUID,
    attempt_no: int,
    seq: int,
    bytes_done: int,
    bytes_total: int | None,
    phase: JobPhase,
) -> str:
    payload = json.dumps(
        {
            "j": str(job_id),
            "a": attempt_no,
            "s": seq,
            "b": bytes_done,
            "t": bytes_total,
            "p": phase.value,
        },
        separators=(",", ":"),
    )
    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("el payload de progreso supera el máximo permitido")
    return payload


class ProgressNotifier:
    def __init__(
        self,
        *,
        job_id: uuid.UUID,
        attempt_no: int,
        send: Callable[[str], Awaitable[None]],
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._job_id = job_id
        self._attempt_no = attempt_no
        self._send = send
        self._monotonic = monotonic
        self._seq = 0
        self._phase = JobPhase.FETCHING
        self._bytes_done = 0
        self._bytes_total: int | None = None
        self._last_failure_logged_at: float | None = None

    def next_payload(
        self,
        *,
        bytes_done: int | None = None,
        bytes_total: int | None = None,
        phase: JobPhase | None = None,
    ) -> str:
        """Construye el siguiente aviso (con `seq` nuevo) sin enviarlo.

        Existe aparte de `notify` para el aviso final, que viaja dentro de la
        transacción que cierra la descarga y no por la conexión AUTOCOMMIT.
        """
        if phase is not None:
            self._phase = phase
        if bytes_done is not None:
            # Sin `bytes_done` (un cambio de fase) se repiten los últimos
            # bytes conocidos, no se inventa un cero.
            self._bytes_done = bytes_done
            self._bytes_total = bytes_total
        self._seq += 1
        return build_progress_payload(
            job_id=self._job_id,
            attempt_no=self._attempt_no,
            seq=self._seq,
            bytes_done=self._bytes_done,
            bytes_total=self._bytes_total,
            phase=self._phase,
        )

    async def notify(
        self,
        *,
        bytes_done: int | None = None,
        bytes_total: int | None = None,
        phase: JobPhase | None = None,
    ) -> None:
        try:
            payload = self.next_payload(
                bytes_done=bytes_done, bytes_total=bytes_total, phase=phase
            )
            await self._send(payload)
        except Exception as exc:
            self._log_failure_once_per_minute(exc)

    def _log_failure_once_per_minute(self, exc: Exception) -> None:
        now = self._monotonic()
        last = self._last_failure_logged_at
        if last is not None and now - last < _FAILURE_LOG_INTERVAL_SECONDS:
            return
        self._last_failure_logged_at = now
        logger.warning(
            "No se pudo publicar el aviso de progreso del job %s (%s)",
            self._job_id,
            type(exc).__name__,
        )
