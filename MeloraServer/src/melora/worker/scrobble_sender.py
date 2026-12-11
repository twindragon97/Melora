"""Bucle del worker que envía los scrobbles del outbox a Last.fm.

Junta la puerta, el plan puro y el SQL. Una petición cada vez, y un lote por turno y
usuario. El ritmo lo da el `LastFmPacer`: sin permiso no se reclama nada, y el que lo obtiene
retiene el cerrojo hasta acabar la llamada. La `sk` se descifra fuera de toda
transacción y nunca se registra.

Fallo de descifrado: el lote ya está `sending`, así que no basta con registrar y seguir (quedaría
colgado hasta el barrido de 120 s, que lo pasaría a `unconfirmed` sin haberse enviado nunca). Se
devuelve a `pending` sin intento y con la espera de un `NOT_SENT`, y se registra con el usuario y
el tipo de la excepción. Nada se envía sin una `sk` válida. Si aun eso falla, el barrido lo deja
`unconfirmed`: la salida segura, porque nunca se reenvía sola.

Logs: sólo códigos, recuentos y el usuario de Melora. Nunca la `sk`, la firma ni nombres.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from melora.lastfm.gate import MAX_JITTER_FRACTION, LastFmGate
from melora.lastfm.love_outcome import LovePlan, plan_love_outcome
from melora.lastfm.love_queue_store import ClaimedLove, LoveQueueStore
from melora.lastfm.pacer import LastFmPacer, Priority
from melora.lastfm.scrobble_outbox_store import ClaimedBatch, ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, ProbeResult, plan_scrobble_outcome
from melora.platform.field_encryption import FieldRef, decrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    LastFmErrorKind,
    ScrobbleEntry,
    ScrobbleResult,
)

logger = logging.getLogger(__name__)

_LINK_TABLE = "lastfm_link"
_SIGNATURE_INVALID = 13
_PRO_REQUIRED = 33
#: 26, 29 y 10: los códigos que mueven la puerta cuando salen en la sonda.
_GATE_CODES_IN_PROBE = frozenset({26, 29, 10})


class ScrobbleGateway(Protocol):
    """Lo que el worker usa del cliente de Last.fm (síncrono: se llama con `to_thread`)."""

    def scrobble(self, session_key: str, entries: list[ScrobbleEntry]) -> list[ScrobbleResult]: ...

    def love(self, session_key: str, artist: str, track: str) -> None: ...

    def unlove(self, session_key: str, artist: str, track: str) -> None: ...

    def get_token(self) -> str: ...


class ScrobbleSender:
    def __init__(
        self,
        store: ScrobbleOutboxStore,
        gate: LastFmGate,
        pacer: LastFmPacer,
        client: ScrobbleGateway,
        keyring_provider: Callable[[], Keyring],
        *,
        window: timedelta,
        max_attempts: int,
        idle_seconds: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        jitter: Callable[[], float] = lambda: random.uniform(0.0, MAX_JITTER_FRACTION),
        on_link_changed: Callable[[uuid.UUID, str], Awaitable[None]] | None = None,
        love_store: LoveQueueStore | None = None,
    ) -> None:
        self._love_store = love_store
        self._on_link_changed = on_link_changed
        self._store = store
        self._gate = gate
        self._pacer = pacer
        self._client = client
        self._keyring_provider = keyring_provider
        self._window = window
        self._max_attempts = max_attempts
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._jitter = jitter
        self._cursor: uuid.UUID | None = None

    @property
    def idle_seconds(self) -> float:
        """Pausa del bucle cuando un turno no hizo ninguna petición (sin trabajo o sin permiso)."""
        return self._idle_seconds

    async def run_turn(self) -> bool:
        """Un turno. Devuelve `True` si hizo alguna petición a Last.fm."""
        await self._store.sweep_stale_sending()
        if self._love_store is not None:
            await self._love_store.sweep_stale_sending()
        state = await self._gate.state()
        if state.is_stopped:
            return False
        if state.breaker_open:
            # Con el disyuntor cerrado sólo se sondea (si toca); nunca se reclama.
            return await self._probe_breaker()
        user_id = await self._next_user_with_turn(include_loves=not state.pro_required)
        if user_id is None:
            return False
        did_request = False
        had_turn = False
        try:
            # R0: el lote se reclama dentro del permiso. Sin permiso las filas ni se tocan.
            async with self._pacer.permit(Priority.P2) as grant:
                if grant and not await self._gate_allows_requests():
                    # Esperar el cerrojo pudo durar segundos y una lectura anterior pudo cerrar la puerta.
                    grant.release_unused()
                elif grant:
                    had_turn = True
                    sent = await self._claim_and_send(user_id)
                    did_request = sent
                    if not sent:
                        grant.release_unused()
            if self._love_store is not None and await self._gate_allows_loves():
                async with self._pacer.permit(Priority.P1) as grant:
                    if grant and not await self._gate_allows_loves():
                        grant.release_unused()
                    elif grant:
                        try:
                            sent = await self._send_one_love(self._love_store, user_id)
                        except BaseException:
                            # Con permiso y fallo, el turno cuenta: si no, el cursor se queda en él para siempre.
                            had_turn = True
                            raise
                        did_request |= sent
                        had_turn |= sent
                        if not sent:
                            grant.release_unused()
        finally:
            if had_turn:
                # El turno del usuario cuenta si tuvo permiso de scrobbles o se le envió un love. Sin eso el
                # cursor se queda: avanzarlo con permisos denegados o vacíos enganchaba la fase a un usuario.
                # En `finally`: si su turno falla siempre, el cursor pasa al siguiente y no lo bloquea.
                self._cursor = user_id
        return did_request

    async def _claim_and_send(self, user_id: uuid.UUID) -> bool:
        batch = await self._store.claim_batch(user_id, window=self._window)
        return batch is not None and await self._send(batch)

    async def _next_user_with_turn(self, *, include_loves: bool) -> uuid.UUID | None:
        """El primero, en orden de cursor, entre quien tiene scrobbles y quien tiene loves.

        Sin `include_loves` (Last.fm exige Pro) la cola de love no cuenta: un usuario con sólo loves saldría
        elegido sin gastar turno, el cursor no avanzaría y los scrobbles de los demás se quedarían sin turno.
        """
        candidates = [await self._store.next_user_with_turn(self._cursor)]
        if self._love_store is not None and include_loves:
            candidates.append(await self._love_store.next_user_with_turn(self._cursor))
        found = [candidate for candidate in candidates if candidate is not None]
        after = self._cursor
        return min(found, key=lambda user: (after is not None and user <= after, user), default=None)

    async def _gate_allows_requests(self) -> bool:
        state = await self._gate.state()
        return not state.is_stopped and not state.breaker_open

    async def _gate_allows_loves(self) -> bool:
        """Love y unlove son de pago: con `pro_required` se retienen en la cola."""
        state = await self._gate.state()
        return not state.is_stopped and not state.breaker_open and not state.pro_required

    async def _send_one_love(self, love_store: LoveQueueStore, user_id: uuid.UUID) -> bool:
        love = await love_store.claim_next(user_id, window=self._window)
        if love is None:
            return False
        session_key = self._decrypt_link_key(
            love.user_id, love.session_key_ciphertext, love.session_key_key_version
        )
        if session_key is None:
            await love_store.apply_plan(love, self._love_plan(love, _not_sent()))
            return False
        error = await self._call_love(love, session_key)
        plan = self._love_plan(love, error)
        if plan.needs_signature_probe:
            plan = self._love_plan(love, error, probe=await self._probe_signature())
        changed = await love_store.apply_plan(love, plan)
        if error is None:
            await self._pacer.note_success()
        await self._signal_gate_code(plan.gate_error_code)
        if plan.mark_auth_error:
            await self._mark_auth_error(love.user_id, love.linked_at)
        logger.info(
            "love.sent user=%s action=%s fate=%s applied=%s error_code=%s",
            love.user_id,
            love.action,
            plan.fate.value,
            changed,
            plan.logged_error_code,
        )
        return True

    def _love_plan(
        self,
        love: ClaimedLove,
        error: LastFmError | None,
        *,
        probe: ProbeResult | None = None,
    ) -> LovePlan:
        return plan_love_outcome(
            error,
            attempts=love.attempts,
            now=self._clock(),
            max_attempts=self._max_attempts,
            jitter_fraction=self._jitter(),
            probe=probe,
        )

    async def _call_love(self, love: ClaimedLove, session_key: str) -> LastFmError | None:
        call = self._client.love if love.action == "love" else self._client.unlove
        try:
            await asyncio.to_thread(call, session_key, love.artist, love.track)
        except LastFmError as error:
            return error
        except Exception as error:  # noqa: BLE001 - la petición pudo salir; repetir un love es inocuo
            logger.error("love.call_failed (%s)", type(error).__name__)
            return LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.MAYBE_DELIVERED)
        return None

    async def _probe_breaker(self) -> bool:
        called = False

        async def call() -> object:
            nonlocal called
            called = True
            return await asyncio.to_thread(self._client.get_token)

        # Dentro del cerrojo (sin ficha): la sonda también es una petición y no debe solaparse con otra.
        async with self._pacer.exclusive() as locked:
            if not locked:
                return False
            result = await self._gate.probe(call)
        logger.info("scrobble.breaker.probe result=%s", result.value)
        return called

    async def _send(self, batch: ClaimedBatch) -> bool:
        session_key = self._decrypt_session_key(batch)
        if session_key is None:
            await self._store.apply_plan(batch.user_id, batch.claim, self._plan(batch, _not_sent()))
            return False
        entries = [
            ScrobbleEntry(
                artist=row.artist,
                track=row.track,
                timestamp=int(row.timestamp),
                album=row.album,
                duration_seconds=row.duration_s,
            )
            for row in batch.rows
        ]
        response = await self._call_scrobble(session_key, entries)
        plan = self._plan(batch, response)
        if plan.needs_signature_probe:
            probe = await self._probe_signature()
            plan = self._plan(batch, response, probe=probe)
        changed = await self._store.apply_plan(batch.user_id, batch.claim, plan)
        if not isinstance(response, LastFmError):
            await self._pacer.note_success()
        await self._signal(plan)
        if plan.mark_auth_error:
            await self._mark_auth_error(batch.user_id, batch.linked_at)
        logger.info(
            "scrobble.batch user=%s rows=%d applied=%d error_code=%s ignored_codes=%s",
            batch.user_id,
            len(batch.rows),
            changed,
            plan.logged_error_code,
            plan.logged_ignored_codes,
        )
        return True

    def _plan(
        self,
        batch: ClaimedBatch,
        response: list[ScrobbleResult] | LastFmError,
        *,
        probe: ProbeResult | None = None,
    ) -> BatchPlan:
        return plan_scrobble_outcome(
            batch.batch_rows,
            response,
            now=self._clock(),
            scrobble_max_attempts=self._max_attempts,
            jitter_fraction=self._jitter(),
            probe=probe,
        )

    def _decrypt_session_key(self, batch: ClaimedBatch) -> str | None:
        return self._decrypt_link_key(batch.user_id, batch.session_key_ciphertext, batch.session_key_key_version)

    def _decrypt_link_key(self, user_id: uuid.UUID, ciphertext: bytes, key_version: int) -> str | None:
        ref = FieldRef(_LINK_TABLE, "session_key_ciphertext", str(user_id))
        try:
            plaintext = decrypt_field(
                self._keyring_provider(), KeyPurpose.USER_SECRETS, ref, ciphertext, key_version
            )
            session_key = plaintext.decode("utf-8")
        except Exception as error:  # noqa: BLE001 - cualquier fallo aquí es "sin sk válida": no se envía
            logger.error("scrobble.decrypt_failed user=%s (%s)", user_id, type(error).__name__)
            return None
        if not session_key:
            logger.error("scrobble.decrypt_failed user=%s (empty)", user_id)
            return None
        return session_key

    async def _call_scrobble(
        self, session_key: str, entries: list[ScrobbleEntry]
    ) -> list[ScrobbleResult] | LastFmError:
        try:
            return await asyncio.to_thread(self._client.scrobble, session_key, entries)
        except LastFmError as error:
            return error
        except Exception as error:  # noqa: BLE001 - la petición pudo salir: ante la duda, `unconfirmed`
            logger.error("scrobble.call_failed (%s)", type(error).__name__)
            return LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.MAYBE_DELIVERED)

    async def _probe_signature(self) -> ProbeResult:
        """`auth.getToken` tras un 13: ¿falla también la firma de una llamada sin sesión?"""
        try:
            await asyncio.to_thread(self._client.get_token)
        except LastFmError as error:
            if error.error_code == _SIGNATURE_INVALID:
                return ProbeResult.SIGNATURE_INVALID
            # 26, 29 o 10 en la sonda también son de la puerta; para el plan sigue siendo inconcluso.
            if error.error_code in _GATE_CODES_IN_PROBE:
                await self._signal_gate_code(error.error_code)
            return ProbeResult.INCONCLUSIVE
        except Exception as error:  # noqa: BLE001
            logger.error("scrobble.signature_probe_failed (%s)", type(error).__name__)
            return ProbeResult.INCONCLUSIVE
        return ProbeResult.OK

    async def _signal(self, plan: BatchPlan) -> None:
        await self._signal_gate_code(plan.gate_error_code)

    async def _signal_gate_code(self, gate_error_code: int | None) -> None:
        if gate_error_code is not None:
            try:
                if gate_error_code == _SIGNATURE_INVALID:
                    # Solo llega aquí con la sonda confirmando el 13.
                    await self._gate.record_signature_stop()
                elif gate_error_code == _PRO_REQUIRED:
                    await self._gate.record_pro_required()
                else:
                    await self._gate.record_auth_failure(
                        LastFmError(LastFmErrorKind.UNAVAILABLE, gate_error_code, Delivery.REJECTED)
                    )
            except Exception as error:  # noqa: BLE001 - las filas ya están aplicadas
                logger.error("scrobble.gate_signal_failed code=%s (%s)", gate_error_code, type(error).__name__)

    async def _mark_auth_error(self, user_id: uuid.UUID, linked_at: datetime) -> None:
        try:
            changed = await self._store.mark_link_auth_error(user_id, linked_at)
        except Exception as error:  # noqa: BLE001 - las filas ya están aplicadas; el turno sigue
            logger.error("scrobble.auth_error_mark_failed user=%s (%s)", user_id, type(error).__name__)
            return
        if not changed:
            return
        # La alerta al admin es este registro.
        logger.error("scrobble.session_revoked user=%s code=9", user_id)
        if self._on_link_changed is None:
            return
        try:
            await self._on_link_changed(user_id, "auth_error")
        except Exception as error:  # noqa: BLE001 - el aviso es accesorio
            logger.warning("scrobble.auth_error_announce_failed user=%s (%s)", user_id, type(error).__name__)

def _not_sent() -> LastFmError:
    return LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.NOT_SENT)


async def _wait_or_stop(stop_event: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)


async def run_scrobble_sender_loop(
    stop_event: asyncio.Event,
    *,
    run_turn: Callable[[], Awaitable[bool]],
    idle_seconds: float,
    pause: Callable[[asyncio.Event, float], Awaitable[None]] = _wait_or_stop,
) -> None:
    """Turnos seguidos mientras haya peticiones; espera `idle_seconds` cuando no hubo ninguna.

    Entre peticiones manda el pacer; esta espera sólo cubre turnos sin petición.
    """
    while not stop_event.is_set():
        did_request = False
        try:
            did_request = await run_turn()
        except Exception as error:  # noqa: BLE001 - un turno roto no tumba el bucle
            logger.error("scrobble.turn_failed (%s)", type(error).__name__)
        if not did_request:
            await pause(stop_event, idle_seconds)
