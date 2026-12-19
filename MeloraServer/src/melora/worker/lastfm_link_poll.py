"""Sondeo y purga de las vinculaciones pendientes con Last.fm.

Un turno cada 5 s: cierra los pendientes vencidos (`expired`), atiende hasta 10 con `next_poll_at`
cumplido por el mismo camino que el botón y el *callback* (`confirm_pending`) y purga los
terminados hace más de 24 h. Un 14 (aún sin autorizar) lo reprograma `confirm_pending` a +5 s (pendiente de menos de 5 min) o +30 s.

Logs: sólo el hecho, el usuario de Melora y el tipo de la excepción. Nunca el mensaje de una
excepción de SQL (arrastra los parámetros: token cifrado y nombre de Last.fm) ni su traza.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from melora.lastfm.link_service import (
    HINT_FAILED,
    LastFmGateway,
    LastFmLinkService,
    LastFmNoPendingError,
    LastFmUnavailableError,
)
from melora.lastfm.link_store import LastFmLinkStore
from melora.lastfm.pacer import LastFmPacer, Priority
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

TURN_SECONDS = 5.0
MAX_PENDING_PER_TURN = 10
FINISHED_RETENTION = timedelta(hours=24)

OnChanged = Callable[[uuid.UUID, str], Awaitable[None]]


class LinkPoller:
    def __init__(
        self,
        store: LastFmLinkStore,
        service: LastFmLinkService,
        gateway: LastFmGateway,
        pacer: LastFmPacer,
        *,
        on_changed: OnChanged | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._service = service
        self._gateway = gateway
        self._pacer = pacer
        self._on_changed = on_changed
        self._clock = clock

    async def run_turn(self) -> None:
        """Un turno. Cada paso es independiente: que falle uno no deja sin hacer los demás."""
        await self._expire_overdue()
        await self._poll_due()
        await self._purge_finished()

    async def _expire_overdue(self) -> None:
        try:
            owners = await self._store.expire_overdue()
        except Exception as error:  # noqa: BLE001 - un turno roto no tumba el bucle
            _log_step_failed("expire", error)
            return
        for user_id in owners:
            await self._announce(user_id, HINT_FAILED)

    async def _poll_due(self) -> None:
        try:
            due = await self._store.due_pending_users(MAX_PENDING_PER_TURN)
        except Exception as error:  # noqa: BLE001
            _log_step_failed("select_due", error)
            return
        for user_id in due:
            hint = await self._confirm_with_permit(user_id)
            if hint is None:
                continue
            await self._announce(user_id, hint)

    async def _confirm_with_permit(self, user_id: uuid.UUID) -> str | None:
        """Sin permiso no se llama a Last.fm y el pendiente sigue vencido para el turno siguiente."""
        try:
            async with self._pacer.permit(Priority.P0) as grant:
                if not grant:
                    return None
                try:
                    return await self._service.confirm_pending(user_id, None, self._gateway)
                except LastFmNoPendingError:
                    grant.release_unused()  # lo cerró otro camino entre el SELECT y el turno: no hubo petición
                    return None
                except DatabaseUnavailableError:
                    # Cerrojo del usuario ocupado: `confirm_pending` lo comprueba antes de canjear, así que no hubo
                    # petición a Last.fm. No es un fallo: el pendiente sigue vencido para el turno siguiente.
                    grant.release_unused()
                    logger.warning("lastfm.poll.lock_busy user=%s; se reintenta en el siguiente turno", user_id)
                    return None
                except LastFmUnavailableError:
                    logger.warning("lastfm.poll.unavailable user=%s; se reintenta en el siguiente turno", user_id)
                    return None
        except Exception as error:  # noqa: BLE001 - un usuario roto (o `read_rate` caído) no deja sin turno a los demás
            _log_step_failed("poll", error, user_id)
            return None

    async def _purge_finished(self) -> None:
        try:
            purged = await self._store.purge_finished_before(self._clock() - FINISHED_RETENTION)
        except Exception as error:  # noqa: BLE001
            _log_step_failed("purge", error)
            return
        if purged:
            logger.info("lastfm.poll.purged count=%d", purged)

    async def _announce(self, user_id: uuid.UUID, hint: str) -> None:
        if self._on_changed is None:
            return
        try:
            await self._on_changed(user_id, hint)
        except Exception as error:  # noqa: BLE001 - el vínculo ya está confirmado; el aviso es accesorio
            _log_step_failed("announce", error)


def _log_step_failed(step: str, error: Exception, user_id: uuid.UUID | None = None) -> None:
    owner = "" if user_id is None else f" user={user_id}"
    logger.error("lastfm.poll.%s_failed%s (%s)", step, owner, type(error).__name__)


async def _wait_or_stop(stop_event: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)


async def run_link_poll_loop(
    stop_event: asyncio.Event,
    *,
    run_turn: Callable[[], Awaitable[None]],
    turn_seconds: float = TURN_SECONDS,
    pause: Callable[[asyncio.Event, float], Awaitable[None]] = _wait_or_stop,
) -> None:
    """Un turno tras otro hasta `stop_event`. `pause` se inyecta para que las pruebas no esperen."""
    while not stop_event.is_set():
        try:
            await run_turn()
        except Exception as error:  # noqa: BLE001 - los pasos ya se protegen; esto es la red de seguridad
            _log_step_failed("turn", error)
        await pause(stop_event, turn_seconds)
