"""Hub de admin de la ficha de una cuenta de la cola (M24c-4 S5c, spec m24c-downloads §4.3).

Hermano de `AdminQueueHub`, con el mismo esquema (relectura como mucho una vez por ventana, marca
limpiada antes de leer, reintento con espera, destinatarios tomados después de leer) pero con una
lectura **por cuenta con interés** y un «último enviado» **por cuenta**. Entrega
`admin.downloads_account.changed` solo a las sesiones que miran **esa** cuenta.

Primera foto: el estado «ya enviado» se lleva por sesión. Una sesión que acaba de anotarse recibe el
siguiente cuerpo aunque coincida con el último enviado a las demás, para que el progreso fluya desde el
principio sin esperar a otro cambio. Las sesiones que ya lo tenían no reciben repetido.

Excepción (R9b): una sesión anotada **después de empezar** una lectura (instante de `register`, reloj
monotónico del registro) no recibe el cuerpo de esa lectura, que es más viejo que su propio GET. Tampoco
se marca servida: la lectura que dispara su `on_noted` le envía el cuerpo aunque coincida con el último
enviado (decisión: redundante como mucho una vez, pero nunca deja a la sesión sin primera foto).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable

from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.hub import Clock, HubEvent, Jitter, Sleep, retry_delay
from melora.realtime.listener import ProgressNotice

logger = logging.getLogger(__name__)

ADMIN_DOWNLOADS_ACCOUNT_CHANGED = "admin.downloads_account.changed"
ADMIN_DOWNLOAD_PROGRESS = "admin.download.progress"
ADMIN_ACCOUNT_MIN_INTERVAL_SECONDS = 1.0

#: Lee el cuerpo del evento de una cuenta (carátulas sin firmar); `None` si la cuenta no existe.
AccountBodyReader = Callable[[uuid.UUID], Awaitable[dict[str, object] | None]]

_VOLATILE_KEYS = frozenset({"generated_at"})
_VOLATILE_JOB_KEYS = frozenset({"progress"})
_VOLATILE_ARTWORK_KEYS = frozenset({"url", "expires_at"})


def _comparable_job(job: object) -> object:
    if not isinstance(job, dict):
        return job
    comparable = {key: value for key, value in job.items() if key not in _VOLATILE_JOB_KEYS}
    artwork = comparable.get("artwork")
    if isinstance(artwork, dict):
        comparable["artwork"] = {
            key: value for key, value in artwork.items() if key not in _VOLATILE_ARTWORK_KEYS
        }
    return comparable


def _comparable(body: dict[str, object]) -> dict[str, object]:
    """El cuerpo sin la hora de lectura, la firma de las carátulas ni el progreso (va por su evento)."""
    comparable = {key: value for key, value in body.items() if key not in _VOLATILE_KEYS}
    jobs = comparable.get("jobs")
    if isinstance(jobs, list):
        comparable["jobs"] = [_comparable_job(job) for job in jobs]
    return comparable


def _has_downloading_job(body: dict[str, object], job_id: str) -> bool:
    jobs = body.get("jobs")
    if not isinstance(jobs, list):
        return False
    return any(
        isinstance(job, dict) and job.get("job_id") == job_id and job.get("state") == "downloading"
        for job in jobs
    )


def _log_unexpected_death(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error(
            "La tarea del hub de cuentas de admin murió inesperadamente (%s)",
            type(exc).__name__,
            exc_info=exc,
        )


class AdminAccountHub:
    def __init__(
        self,
        read: AccountBodyReader,
        interest: AdminAccountInterest,
        deliver: Callable[[uuid.UUID, uuid.UUID, HubEvent], None],
        *,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = random.random,
        min_interval_seconds: float = ADMIN_ACCOUNT_MIN_INTERVAL_SECONDS,
    ) -> None:
        self._read = read
        self._interest = interest
        self._deliver = deliver
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter
        self._min_interval_seconds = min_interval_seconds
        #: `cuenta -> último cuerpo comparable enviado`; se olvida cuando nadie la mira.
        self._last_sent: dict[uuid.UUID, dict[str, object]] = {}
        #: `cuenta -> sesiones que ya tienen ese último cuerpo`.
        self._served: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._last_read_at: float | None = None
        self._dirty = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="realtime-admin-account-hub")
        self._task.add_done_callback(_log_unexpected_death)

    def mark_dirty(self) -> None:
        self._dirty.set()

    def notify_progress(self, notice: ProgressNotice) -> None:
        """Reenvía el progreso de un job a las sesiones que miran una cuenta cuya última foto enviada
        lo tiene en `downloading` (spec m24c-downloads §4.3, tabla §4.6).

        No usa `is_paused_by_you`: la pausa propia es privada y aquí no cuenta. No lleva `version`.
        El orden `(attempt, seq)` y los avisos repetidos los resuelve ya `ProgressCache.update`, que
        rechaza lo atrasado o repetido antes de que el aviso llegue a ningún hub; aquí no se repite.
        """
        job_id = str(notice.job_id)
        event = HubEvent(
            type=ADMIN_DOWNLOAD_PROGRESS,
            data={
                "job_id": job_id,
                "attempt": notice.attempt_no,
                "seq": notice.seq,
                "bytes_done": notice.bytes_done,
                "bytes_total": notice.bytes_total,
                "phase": str(notice.phase),
            },
        )
        for account_id, last_sent in tuple(self._last_sent.items()):
            if not _has_downloading_job(last_sent, job_id):
                continue
            for session_id, actor_user_id in self._interest.sessions_for(account_id).items():
                try:
                    self._deliver(session_id, actor_user_id, event)
                except Exception as exc:
                    logger.warning("Entrega del hub de cuentas de admin fallida (%s)", type(exc).__name__)

    def cancel(self) -> asyncio.Task[None]:
        """Pide parar la tarea y la devuelve para que quien cierre pueda esperarla."""
        self._task.cancel()
        return self._task

    async def _run(self) -> None:
        failures = 0
        while True:
            await self._dirty.wait()
            if self._last_read_at is not None:
                remaining = self._last_read_at + self._min_interval_seconds - self._clock()
                if remaining > 0:
                    await self._sleep(remaining)
            # Se limpia justo antes de releer: un cambio durante la lectura vuelve a marcar.
            self._dirty.clear()
            watched = self._interest.watched_accounts()
            self._forget_unwatched(watched)
            if not watched:
                continue
            self._last_read_at = self._clock()
            try:
                for account_id in watched:
                    read_started_at = self._interest.generation()
                    body = await self._read(account_id)
                    self._announce(account_id, body, read_started_at)
            except Exception as exc:
                failures += 1
                logger.warning("Lectura del hub de cuentas de admin fallida (%s)", type(exc).__name__)
                self._dirty.set()
                await self._sleep(retry_delay(failures, self._jitter))
                continue
            failures = 0

    def _forget_unwatched(self, watched: set[uuid.UUID]) -> None:
        # Sin interés nadie ve lo que pasa: el próximo interesado parte de un GET propio.
        for account_id in [key for key in self._last_sent if key not in watched]:
            del self._last_sent[account_id]
            self._served.pop(account_id, None)

    def _announce(
        self, account_id: uuid.UUID, body: dict[str, object] | None, read_started_at: int
    ) -> None:
        if body is None:
            self._last_sent.pop(account_id, None)
            self._served.pop(account_id, None)
            return
        comparable = _comparable(body)
        # Los destinatarios se piden aquí, después de leer: un `forget_user` que llegó durante la
        # lectura debe surtir efecto.
        recipients = self._interest.sessions_for(account_id)
        if not recipients:
            return
        changed = comparable != self._last_sent.get(account_id)
        already_served = set() if changed else self._served.get(account_id, set())
        # Una sesión anotada después de empezar esta lectura ya tiene un GET más nuevo que este cuerpo:
        # no se le envía y no se marca servida, así la lectura que dispara su `on_noted` sí se lo envía.
        # Se ordena por generación y no por reloj: con un reloj, un empate sería tardía (y, si la lectura
        # que dispara su `on_noted` empezara en el mismo instante, también lo sería ahí y no recibiría
        # nunca su foto) o temprana (y recibiría una foto más vieja que su GET).
        late = {
            session_id
            for session_id in recipients
            if (noted := self._interest.noted_generation(session_id)) is not None and noted > read_started_at
        }
        targets = {
            session_id: actor
            for session_id, actor in recipients.items()
            if session_id not in already_served and session_id not in late
        }
        self._last_sent[account_id] = comparable
        self._served[account_id] = set(recipients) - late
        event = HubEvent(type=ADMIN_DOWNLOADS_ACCOUNT_CHANGED, data=body)
        for session_id, actor_user_id in targets.items():
            try:
                self._deliver(session_id, actor_user_id, event)
            except Exception as exc:
                # Un destinatario que falla no debe privar de la entrega a los demás.
                logger.warning("Entrega del hub de cuentas de admin fallida (%s)", type(exc).__name__)
