"""Bucle del worker que lee las señales de Last.fm de cada usuario (M23a S7, spec m23a-signals §3, §5.1, §6).

Un turno es de un usuario `linked` con trabajo vencido y hasta `calls_per_turn` llamadas. Toda lectura
sale por `LastFmClient.read` y por el `LastFmPacer`: se pide permiso antes de cada llamada y, si se
deniega, el turno acaba sin esperar. El disyuntor abierto o la parada de instancia detienen el turno
antes de empezar. Ningún error cambia `lastfm_link` (§6).

Logs: sólo el usuario de Melora, la señal y los códigos. Nunca el nombre de Last.fm ni lo leído.
El grafo compartido (S8) y el evaluador (S10) no están aquí.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Protocol

from melora.lastfm.gate import LastFmGate
from melora.lastfm.pacer import LastFmPacer
from melora.lastfm.signal_policy import loved_rows, recent_rows, top_artist_rows, top_track_rows
from melora.lastfm.signal_store import LinkGuard, PostgresSignalStore
from melora.lastfm.signal_turn_store import SignalTurn, SignalTurnStore
from melora.lastfm.signal_turns import (
    LOVED_FULL,
    LOVED_INCREMENTAL,
    MAX_DUE_JITTER_FRACTION,
    RECENT,
    DueSignal,
    ErrorPlan,
    next_due_after_success,
    pick_next,
    plan_read_error,
    priority_for,
    request_for,
)
from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    LastFmErrorKind,
    LastFmReadError,
    LastFmReadErrorKind,
)
from melora.providers.lastfm_signal_parsers import (
    parse_loved_tracks,
    parse_recent_tracks,
    parse_top_artists,
    parse_top_tracks,
)

logger = logging.getLogger(__name__)

#: Los éxitos se anotan en lote para no escribir `lastfm_instance_state` en cada llamada (spec §5.1).
_SUCCESS_FLUSH_EVERY = 20


class SignalGateway(Protocol):
    """Lo que el worker usa del cliente de Last.fm (síncrono: se llama con `to_thread`)."""

    def read(self, method: str, params: dict[str, str]) -> dict[str, object]: ...


class SignalReader:
    def __init__(
        self,
        turns: SignalTurnStore,
        signals: PostgresSignalStore,
        gate: LastFmGate,
        pacer: LastFmPacer,
        client: SignalGateway,
        *,
        calls_per_turn: int,
        idle_seconds: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        jitter: Callable[[], float] = lambda: random.uniform(0.0, MAX_DUE_JITTER_FRACTION),
    ) -> None:
        self._turns = turns
        self._signals = signals
        self._gate = gate
        self._pacer = pacer
        self._client = client
        self._calls_per_turn = calls_per_turn
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._jitter = jitter
        self._unflushed_successes = 0

    @property
    def idle_seconds(self) -> float:
        """Pausa del bucle cuando un turno no hizo ninguna petición (sin trabajo o sin permiso)."""
        return self._idle_seconds

    async def run_turn(self) -> bool:
        """Un turno. Devuelve `True` si hizo alguna petición a Last.fm."""
        if not await self._gate_allows_requests():
            return False
        turn = await self._turns.claim_turn(self._clock())
        if turn is None:
            return False
        calls = 0
        while calls < self._calls_per_turn:
            due = pick_next(await self._turns.due_signals(turn.guard.user_id, self._clock()))
            if due is None:
                break
            outcome = await self._read_one(turn, due)
            if outcome is _Outcome.NO_PERMIT:
                break
            calls += 1
            if outcome is _Outcome.STOP_TURN:
                break
        return calls > 0

    async def _gate_allows_requests(self) -> bool:
        state = await self._gate.state()
        return not state.is_stopped and not state.breaker_open

    async def _read_one(self, turn: SignalTurn, due: DueSignal) -> _Outcome:
        guard = turn.guard
        sweep_pass = None
        if due.signal == LOVED_FULL:
            sweep_pass = await self._loved_sweep_pass(guard, due)
            if sweep_pass is None:
                return _Outcome.STOP_TURN
        page = due.page_cursor or 1
        request = request_for(due.signal, turn.username, self._clock(), page)
        async with self._pacer.permit(priority_for(due.signal)) as granted:
            if not granted:
                return _Outcome.NO_PERMIT
            # La única lectura del módulo, dentro del permiso (prueba de arquitectura A-L2).
            try:
                body = await asyncio.to_thread(self._client.read, request.method, request.params)
            except LastFmReadError as error:
                body = error
            except Exception as error:  # noqa: BLE001 - lo inesperado se trata como una caída pasajera
                logger.error("signals.call_failed (%s)", type(error).__name__)
                body = LastFmReadError(LastFmReadErrorKind.TRANSIENT, request.method)
        if isinstance(body, LastFmReadError):
            return await self._record_error(guard, due, body)
        await self._note_success()
        try:
            applied = await self._store_read(guard, due, body, sweep_pass, page)
        except LastFmReadError as error:  # los parsers lanzan `MALFORMED`
            return await self._record_error(guard, due, error)
        return _Outcome.CONTINUE if applied else _Outcome.STOP_TURN

    async def _loved_sweep_pass(self, guard: LinkGuard, due: DueSignal) -> int | None:
        """Sigue el barrido en curso o abre uno nuevo (`page_cursor` vacío)."""
        if due.page_cursor is not None:
            return due.current_pass
        now = self._clock()
        return await self._signals.start_loved_sweep(
            guard, next_due_at=next_due_after_success(LOVED_FULL, now, self._jitter())
        )

    async def _store_read(
        self, guard: LinkGuard, due: DueSignal, body: Any, sweep_pass: int | None, page: int
    ) -> bool:
        """Guarda lo leído. `False` si el vínculo cambió durante la lectura y se descartó."""
        now = self._clock()
        next_due_at = next_due_after_success(due.signal, now, self._jitter())
        signal = due.signal
        if signal == LOVED_INCREMENTAL:
            write = await self._signals.merge_loved_incremental(
                guard, loved_rows(parse_loved_tracks(body).rows), now=now, next_due_at=next_due_at
            )
            return write.applied
        if signal == LOVED_FULL:
            assert sweep_pass is not None
            loved = parse_loved_tracks(body)
            sweep = await self._signals.record_loved_page(
                guard,
                sweep_pass=sweep_pass,
                page=page,
                total_pages=loved.total_pages,
                rows=loved_rows(loved.rows),
                now=now,
                next_due_at=next_due_at,
            )
            return sweep.applied
        if signal == RECENT:
            recent = parse_recent_tracks(body)
            write = await self._signals.replace_signal(
                guard, signal, recent_rows(recent.rows), now=now, next_due_at=next_due_at, observed_total=recent.total
            )
            return write.applied
        if signal.startswith("top_artists"):
            page_read = parse_top_artists(body)
            rows = top_artist_rows(page_read.rows, "1month" if signal.endswith("1month") else "overall")
        else:
            page_read = parse_top_tracks(body)
            rows = top_track_rows(page_read.rows, "1month" if signal.endswith("1month") else "overall")
        write = await self._signals.replace_signal(guard, signal, rows, now=now, next_due_at=next_due_at)
        return write.applied

    async def _record_error(self, guard: LinkGuard, due: DueSignal, error: LastFmReadError) -> _Outcome:
        plan = plan_read_error(
            error,
            now=self._clock(),
            consecutive_failures=due.consecutive_failures,
            jitter_fraction=self._jitter(),
        )
        write = await self._signals.record_failure(
            guard,
            due.signal,
            plan.outcome,
            now=self._clock(),
            next_due_at=plan.next_due_at,
            counts_as_failure=plan.counts_as_failure,
        )
        await self._signal_gate(plan)
        if not write.applied:
            return _Outcome.STOP_TURN
        logger.info(
            "signals.read_failed user=%s signal=%s kind=%s error_code=%s",
            guard.user_id,
            due.signal,
            error.kind.value,
            error.error_code,
        )
        return _Outcome.STOP_TURN if plan.ends_turn else _Outcome.CONTINUE

    async def _signal_gate(self, plan: ErrorPlan) -> None:
        """Un 29 abre el disyuntor y baja `r`; un 10 o un 26 paran la instancia."""
        if plan.gate_error_code is None:
            return
        try:
            await self._gate.record_auth_failure(
                LastFmError(LastFmErrorKind.UNAVAILABLE, plan.gate_error_code, Delivery.REJECTED)
            )
        except Exception as error:  # noqa: BLE001 - el fallo de la señal ya está anotado
            logger.error("signals.gate_signal_failed code=%s (%s)", plan.gate_error_code, type(error).__name__)

    async def _note_success(self) -> None:
        """Suma un éxito real de Last.fm; cada `_SUCCESS_FLUSH_EVERY` los escribe de una vez."""
        self._unflushed_successes += 1
        if self._unflushed_successes < _SUCCESS_FLUSH_EVERY:
            return
        count, self._unflushed_successes = self._unflushed_successes, 0
        try:
            await self._pacer.record_successes(count)
        except Exception as error:  # noqa: BLE001 - la llamada ya salió; es contabilidad
            logger.error("signals.pacer_successes_failed (%s)", type(error).__name__)


class _Outcome(Enum):
    """Qué hace el turno tras una lectura."""

    CONTINUE = "continue"
    NO_PERMIT = "no_permit"
    STOP_TURN = "stop_turn"
