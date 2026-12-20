"""Bucle del worker que lee las señales de Last.fm de cada usuario.

Un turno es de un usuario `linked` con trabajo vencido y hasta `calls_per_turn` llamadas. Toda lectura
sale por `LastFmClient.read` y por el `LastFmPacer`: se pide permiso antes de cada llamada y, si se
deniega, el turno acaba sin esperar. El disyuntor abierto o la parada de instancia detienen el turno
antes de empezar. Ningún error cambia `lastfm_link`.

Logs: sólo el usuario de Melora, la señal y los códigos. Nunca el nombre de Last.fm ni lo leído.
El grafo compartido por artista se lee con lo que sobra del presupuesto del turno, tras las señales del
usuario, y por el mismo camino de permiso y errores. Al acabar el turno se llama al evaluador de readiness, que
sólo lee la base y decide por su propio `next_eval_at`.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any, Protocol
from uuid import UUID

import asyncpg
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, StatementError

from melora.lastfm.artist_graph import (
    CONSERVED_RETRY,
    GRAPH_PRIORITY,
    SIMILAR,
    STATUS_UNKNOWN,
    TAGS,
    TOP_TRACKS,
    UNKNOWN_STREAK_ALERT,
    CachedArtist,
    GraphSeed,
    GraphWork,
    autocorrect_moved,
    due_graph_work,
    graph_request,
    is_unknown_artist,
    next_due_for,
    pick_graph_work,
    pool_top_tracks_work,
    status_for,
)
from melora.lastfm.cache_budget import CATEGORY_CHARTS, CATEGORY_GRAPH
from melora.lastfm.gate import CODE_INVALID_KEY, CODE_RATE_LIMIT, CODE_SUSPENDED, LastFmGate
from melora.lastfm.pacer import LastFmPacer, Priority
from melora.lastfm.signal_policy import loved_rows, recent_rows, top_artist_rows, top_track_rows
from melora.lastfm.signal_purge import PURGE_INTERVAL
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
from melora.personalization.duration_demand import DurationRequest
from melora.personalization.profile import TrackKey
from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    LastFmErrorKind,
    LastFmReadError,
    LastFmReadErrorKind,
)
from melora.providers.lastfm_signal_parsers import (
    ArtistPage,
    TagTopTrackRow,
    parse_artist_top_tracks,
    parse_loved_tracks,
    parse_recent_tracks,
    parse_similar_artists,
    parse_tag_top_tracks,
    parse_top_artists,
    parse_top_tags,
    parse_top_tracks,
    parse_track_duration,
)

logger = logging.getLogger(__name__)

#: Fallos seguidos tras los que una semilla deja de esperarse para dar por hecho el barrido inicial.
#: Con el retroceso son ~3,5 min de intentos: bastan para no confundir un fallo pasajero con uno persistente.
GRAPH_STALLED_AFTER_FAILURES = 3

TRACK_GET_INFO = "track.getInfo"
TAG_GET_TOP_TRACKS = "tag.getTopTracks"
#: Filas que se piden por etiqueta.
TAG_TOP_TRACKS_LIMIT = "50"
#: Reposo de un usuario con demanda de mixes cuando no hay duración que pedir; acota los turnos vacíos del claim.
DURATION_IDLE = timedelta(minutes=10)
CODE_PRO_REQUIRED = 33
# Lectura sin firma de un artista fijo: no lleva datos de ningún usuario.
PRO_PROBE_METHOD = "artist.getTopTags"
PRO_PROBE_PARAMS = {"artist": "The Beatles"}
PRO_PROBE_GATE_CODES = frozenset({CODE_INVALID_KEY, CODE_SUSPENDED, CODE_RATE_LIMIT})


def _log_dropped(signal: str, dropped: int) -> None:
    """Filas que el parser descartó: sólo el recuento, nunca nombres."""
    if dropped:
        logger.info("signals.rows_dropped signal=%s dropped=%d", signal, dropped)

def _parse_graph_page(kind: str, body: Any) -> ArtistPage[Any]:
    """Un parser por tipo de grafo; un tipo nuevo sin parser falla en vez de leerse con el de otro."""
    if kind == SIMILAR:
        return parse_similar_artists(body)
    if kind == TAGS:
        return parse_top_tags(body)
    if kind == TOP_TRACKS:
        return parse_artist_top_tracks(body)
    raise ValueError(f"tipo de grafo sin parser: {kind}")


class SignalGateway(Protocol):
    """Lo que el worker usa del cliente de Last.fm (síncrono: se llama con `to_thread`)."""

    def read(self, method: str, params: dict[str, str]) -> dict[str, object]: ...


class ArtistGraphPort(Protocol):
    """Lo que el turno usa del almacén del grafo (`PostgresArtistGraphStore`)."""

    async def seeds(self, user_id: UUID) -> list[GraphSeed]: ...

    async def cached(self, artist_keys: Sequence[str]) -> dict[str, CachedArtist]: ...

    async def record(
        self,
        guard: LinkGuard,
        work: GraphWork,
        status: str,
        rows: Sequence[Any],
        *,
        queried_name: str | None,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool: ...


class ReadinessPort(Protocol):
    """Lo que el turno usa del evaluador (`PostgresReadinessEvaluator`): sin llamadas a Last.fm."""

    async def evaluate_if_due(
        self, user_id: UUID, now: datetime, *, reads_made: bool, stalled_seeds: frozenset[str]
    ) -> object: ...


class DurationStorePort(Protocol):
    """Lo que el turno usa de `PostgresTrackDurationStore`."""

    async def record_from_track_info(self, key: tuple[str, str], duration_s: int | None) -> None: ...


class TagStorePort(Protocol):
    """Lo que el turno usa de `PostgresTagCacheStore`."""

    async def record(
        self,
        tag_key: str,
        tag_name: str,
        status: str,
        rows: Sequence[TagTopTrackRow],
        *,
        next_due_at: datetime,
    ) -> None: ...


class QuotaPort(Protocol):
    async def over_quota(self, category: str) -> bool: ...


class GracePurgePort(Protocol):
    """Lo que el bucle usa de `PostgresSignalPurger`: borra señales de cuentas fuera de gracia."""

    async def purge_expired(self, now: datetime) -> int: ...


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
        graph: ArtistGraphPort | None = None,
        readiness: ReadinessPort | None = None,
        purger: GracePurgePort | None = None,
        duration_demand: Callable[[UUID], Awaitable[Sequence[DurationRequest]]] | None = None,
        duration_store: DurationStorePort | None = None,
        pool_demand: Callable[[UUID], Awaitable[Sequence[tuple[str, str]]]] | None = None,
        tag_demand: Callable[[UUID], Awaitable[Sequence[tuple[str, str]]]] | None = None,
        tag_store: TagStorePort | None = None,
        quota: QuotaPort | None = None,
        on_loved_read: Callable[[UUID], Awaitable[None]] | None = None,
        radio_demand: Callable[[UUID], Awaitable[Sequence[GraphWork]]] | None = None,
    ) -> None:
        if (duration_demand is None) != (duration_store is None):
            raise ValueError("duration_demand y duration_store van juntos")
        if (tag_demand is None) != (tag_store is None):
            raise ValueError("tag_demand y tag_store van juntos")
        self._quota = quota
        self._radio_demand = radio_demand
        self._on_loved_read = on_loved_read
        # Se consulta una vez por turno; con la cuota agotada ese turno no pide ni guarda de la categoría.
        self._graph_frozen = False
        self._charts_frozen = False
        self._tag_demand = tag_demand
        self._tag_store = tag_store
        self._tag_deferred: dict[str, datetime] = {}
        self._tag_failures: dict[str, int] = {}
        self._pool_demand = pool_demand
        self._duration_demand = duration_demand
        self._duration_store = duration_store
        self._duration_idle: dict[UUID, datetime] = {}
        self._duration_deferred: dict[TrackKey, datetime] = {}
        self._duration_failures: dict[TrackKey, int] = {}
        self._purger = purger
        self._next_purge_at: datetime | None = None
        self._graph = graph
        self._readiness = readiness
        self._graph_deferred: dict[tuple[str, str], datetime] = {}
        # Fallos seguidos por (artista, kind); como el aplazamiento, se pierde al reiniciar.
        self._graph_failures: dict[tuple[str, str], int] = {}
        self._unknown_streak = 0
        self._autocorrect_moved_count = 0
        self._turns = turns
        self._signals = signals
        self._gate = gate
        self._pacer = pacer
        self._client = client
        self._calls_per_turn = calls_per_turn
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._jitter = jitter

    @property
    def idle_seconds(self) -> float:
        """Pausa del bucle cuando un turno no hizo ninguna petición (sin trabajo o sin permiso)."""
        return self._idle_seconds

    async def run_turn(self) -> bool:
        """Un turno. Devuelve `True` si hizo alguna petición a Last.fm."""
        await self._purge_expired_if_due()  # es local: corre aunque la puerta de Last.fm esté cerrada
        if not await self._gate_allows_requests():
            return False
        now = self._clock()
        self._duration_idle = {user: until for user, until in self._duration_idle.items() if until > now}
        turn = await self._turns.claim_turn(now, idle_users=frozenset(self._duration_idle))
        if turn is None:
            return False
        await self._refresh_quota()
        calls = 0
        pending_durations: list[DurationRequest] | None = None  # una vez por turno, no por llamada
        pending_pool: list[GraphWork] | None = None
        pending_radio: list[GraphWork] | None = None
        pending_tags: list[tuple[str, str]] | None = None
        # Con `top_tracks` o etiquetas recién pedidos puede haber ya duraciones que pedir: sin reposo.
        pool_had_work = False
        while calls < self._calls_per_turn:
            due = pick_next(await self._turns.due_signals(turn.guard.user_id, self._clock()))
            if due is not None:
                outcome = await self._read_one(turn, due)
            else:
                # Las señales del usuario van primero, luego el grafo de las semillas, los `top_tracks` del pool de
                # Discovery, las etiquetas del relleno y al final las duraciones de los mixes: las de
                # Discovery necesitan esas pistas y las filas de las etiquetas aportan duraciones.
                # La semilla de una radio `on_demand` en llenado va antes que las del perfil. Tras leer
                # su `similar` se vuelve a pedir la demanda: sólo entonces se conocen los similares.
                if pending_radio is None:
                    pending_radio = await self._pending_radio_work(turn)
                work = pending_radio.pop(0) if pending_radio else None
                if work is not None and work.kind == SIMILAR:
                    pending_radio = None
                if work is None:
                    work = await self._next_graph_work(turn)
                if work is None:
                    if pending_pool is None:
                        pending_pool = await self._pending_pool_work(turn)
                        pool_had_work = bool(pending_pool)
                    work = pending_pool.pop(0) if pending_pool else None
                if work is not None:
                    outcome = await self._read_graph(turn, work)
                else:
                    if pending_tags is None:
                        pending_tags = await self._pending_tags(turn)
                        pool_had_work = pool_had_work or bool(pending_tags)
                    if pending_tags:
                        outcome = await self._read_tag(turn, pending_tags.pop(0))
                    else:
                        if pending_durations is None:
                            pending_durations = await self._pending_durations(turn, may_idle=not pool_had_work)
                        if not pending_durations:
                            break
                        outcome = await self._read_duration(turn, pending_durations.pop(0))
            if outcome is _Outcome.NO_PERMIT:
                break
            calls += 1
            if outcome is _Outcome.STOP_TURN:
                break
        await self._evaluate_readiness(turn, reads_made=calls > 0)
        return calls > 0

    async def _refresh_quota(self) -> None:
        if self._quota is None:
            return
        self._graph_frozen = await self._quota.over_quota(CATEGORY_GRAPH)
        self._charts_frozen = await self._quota.over_quota(CATEGORY_CHARTS)

    async def _purge_expired_if_due(self) -> None:
        """`auth_error` y `unknown_user` pasada la gracia de 7 d. Una vez por `PURGE_INTERVAL`."""
        if self._purger is None:
            return
        now = self._clock()
        if self._next_purge_at is not None and now < self._next_purge_at:
            return
        self._next_purge_at = now + PURGE_INTERVAL
        try:
            await self._purger.purge_expired(now)
        except Exception as error:  # noqa: BLE001 - no impide leer; se reintenta en el intervalo siguiente
            logger.error("signals.grace_purge_failed (%s)", type(error).__name__)

    async def _evaluate_readiness(self, turn: SignalTurn, *, reads_made: bool) -> None:
        """Al final del turno, con lo ya leído: en cada turno con llamadas hasta el barrido inicial.

        Un turno sin llamadas sólo evalúa si `next_eval_at` venció (el plazo de 6 h, el de 15 min
        con semillas pendientes en `insufficient`, o el adelanto de `PUT settings`); no cuenta como lectura, o una
        semilla aplazada haría evaluar en cada ciclo.
        """
        if self._readiness is None:
            return
        try:
            await self._readiness.evaluate_if_due(
                turn.guard.user_id, self._clock(), reads_made=reads_made, stalled_seeds=self._stalled_seeds()
            )
        except Exception as error:  # noqa: BLE001 - la lectura ya está guardada; se reintenta en el turno siguiente
            logger.error("signals.readiness_failed user=%s (%s)", turn.guard.user_id, type(error).__name__)

    async def _gate_allows_requests(self) -> bool:
        state = await self._gate.state()
        if state.is_stopped or state.breaker_open:
            return False
        if not state.reads_allowed:
            await self._probe_pro_required()
            return False
        return True

    async def _probe_pro_required(self) -> None:
        """Con Pro exigido no se lee a nadie; una lectura fija comprueba cada cierto tiempo si ya no hace falta.

        Sólo llama quien consigue la reserva en base, así que ni dos workers ni un reinicio la multiplican.
        """
        try:
            async with self._pacer.exclusive() as locked:
                # La reserva va dentro del cerrojo: sin él, gastaría el turno de la sonda sin llamar.
                if not locked or not await self._gate.reserve_pro_probe():
                    return
                try:
                    await asyncio.to_thread(self._client.read, PRO_PROBE_METHOD, PRO_PROBE_PARAMS)
                except LastFmReadError as error:
                    await self._settle_pro_probe_error(error)
                    return
            await self._gate.clear_pro_required()
        except Exception as error:  # noqa: BLE001 - la sonda se reserva de nuevo cuando venza
            logger.error("signals.pro_probe_failed (%s)", type(error).__name__)

    async def _settle_pro_probe_error(self, error: LastFmReadError) -> None:
        """Un 33 no cambia nada; 29, 26 y 10 van a la puerta como en cualquier lectura."""
        if error.error_code in PRO_PROBE_GATE_CODES:
            await self._gate.record_auth_failure(
                LastFmError(LastFmErrorKind.UNAVAILABLE, error.error_code, Delivery.REJECTED)
            )

    async def _read_one(self, turn: SignalTurn, due: DueSignal) -> _Outcome:
        guard = turn.guard
        sweep_pass = None
        if due.signal == LOVED_FULL:
            sweep_pass = await self._loved_sweep_pass(guard, due)
            if sweep_pass is None:
                return _Outcome.STOP_TURN
        page = due.page_cursor or 1
        request = request_for(due.signal, turn.username, self._clock(), page)
        body = await self._call(priority_for(due.signal), request.method, request.params)
        if body is None:
            return _Outcome.NO_PERMIT
        if isinstance(body, LastFmReadError):
            return await self._record_error(guard, due, body)
        try:
            applied = await self._store_read(guard, due, body, sweep_pass, page)
        except LastFmReadError as error:  # los parsers lanzan `MALFORMED`
            return await self._record_error(guard, due, error)
        except StatementError as error:
            if not _is_data_error(error):
                raise
            # Un valor que la base rechaza se trata como `malformed`; si no, el turno nunca
            # avanzaría `next_due_at` y repetiría la llamada a Last.fm en cada ciclo.
            logger.error("signals.store_rejected_data signal=%s (%s)", due.signal, type(error).__name__)
            return await self._record_rejected_data(guard, due, request.method)
        if applied:
            await self._announce_loved_read(guard, due.signal)
        await self._pacer.note_success()
        return _Outcome.CONTINUE if applied else _Outcome.STOP_TURN

    async def _announce_loved_read(self, guard: LinkGuard, signal: str) -> None:
        """Avisa a la tarjeta de Last.fm de que una lectura de loved cambió su estado aunque no cambien recuentos.

        Como el runner de loved, un fallo del aviso se registra (sólo el tipo) y no tumba el turno: la lectura
        ya está confirmada y, si se pierde el aviso, el cliente relee al reconectar.
        """
        if self._on_loved_read is None or signal not in (LOVED_INCREMENTAL, LOVED_FULL):
            return
        try:
            await self._on_loved_read(guard.user_id)
        except Exception as error:  # noqa: BLE001 - el aviso es best-effort
            logger.warning("signals.loved_notify_failed signal=%s (%s)", signal, type(error).__name__)

    async def _record_rejected_data(self, guard: LinkGuard, due: DueSignal, method: str) -> _Outcome:
        try:
            return await self._record_error(guard, due, LastFmReadError(LastFmReadErrorKind.MALFORMED, method))
        except StatementError as error:
            if not _is_data_error(error):
                raise  # con la base caída no se puede anotar nada
            logger.error("signals.record_failure_rejected signal=%s (%s)", due.signal, type(error).__name__)
            return _Outcome.STOP_TURN

    async def _call(
        self, priority: Priority, method: str, params: dict[str, str]
    ) -> dict[str, object] | LastFmReadError | None:
        """Una lectura con permiso. `None`: el pacer lo denegó y no se llamó."""
        async with self._pacer.permit(priority) as granted:
            if not granted:
                return None
            # La única lectura del módulo, dentro del permiso (lo comprueba una prueba de arquitectura).
            try:
                return await asyncio.to_thread(self._client.read, method, params)
            except LastFmReadError as error:
                return error
            except Exception as error:  # noqa: BLE001 - lo inesperado se trata como una caída pasajera
                logger.error("signals.call_failed (%s)", type(error).__name__)
                return LastFmReadError(LastFmReadErrorKind.TRANSIENT, method)

    async def _next_graph_work(self, turn: SignalTurn) -> GraphWork | None:
        if self._graph is None or self._graph_frozen:
            return None
        now = self._clock()
        self._graph_deferred = {key: at for key, at in self._graph_deferred.items() if at > now}
        seeds = await self._graph.seeds(turn.guard.user_id)
        cached = await self._graph.cached([seed.artist_key for seed in seeds])
        return pick_graph_work(seeds, cached, self._graph_deferred, now)

    async def _pending_radio_work(self, turn: SignalTurn) -> list[GraphWork]:
        """`similar` y `top_tracks` de las radios `on_demand` en llenado que faltan o vencieron; sin radio, ninguno."""
        if self._graph is None or self._radio_demand is None or self._graph_frozen:
            return []
        user_id = turn.guard.user_id
        wanted = await self._radio_demand(user_id)
        now = self._clock()
        cached = await self._graph.cached([work.seed.artist_key for work in wanted])
        work = due_graph_work(wanted, cached, self._graph_deferred, now)
        if work:
            self._duration_idle.pop(user_id, None)
        return work

    async def _pending_pool_work(self, turn: SignalTurn) -> list[GraphWork]:
        """`top_tracks` del pool de Discovery que faltan o vencieron; sin demanda de mixes, ninguno."""
        if self._graph is None or self._pool_demand is None or self._graph_frozen:
            return []
        user_id = turn.guard.user_id
        pool = [GraphSeed(key, name) for key, name in await self._pool_demand(user_id)]
        now = self._clock()
        cached = await self._graph.cached([seed.artist_key for seed in pool])
        work = pool_top_tracks_work(pool, cached, self._graph_deferred, now)
        if work:
            self._duration_idle.pop(user_id, None)
        return work

    async def _pending_tags(self, turn: SignalTurn) -> list[tuple[str, str]]:
        """Etiquetas del relleno que faltan o vencieron; sin la bandera `needs_tag_fill`, ninguna."""
        if self._tag_demand is None or self._charts_frozen:
            return []
        user_id = turn.guard.user_id
        now = self._clock()
        self._tag_deferred = {key: at for key, at in self._tag_deferred.items() if at > now}
        wanted = await self._tag_demand(user_id)
        pending = [(key, name) for key, name in wanted if key not in self._tag_deferred]
        if pending:
            self._duration_idle.pop(user_id, None)
        return pending

    async def _read_tag(self, turn: SignalTurn, tag: tuple[str, str]) -> _Outcome:
        """`tag.getTopTracks`. Error 6 y respuesta vacía se guardan (7 d); el resto se aplaza en memoria."""
        tag_key, tag_name = tag
        body = await self._call(GRAPH_PRIORITY, TAG_GET_TOP_TRACKS, {"tag": tag_name, "limit": TAG_TOP_TRACKS_LIMIT})
        if body is None:
            return _Outcome.NO_PERMIT
        if isinstance(body, LastFmReadError):
            if body.kind is LastFmReadErrorKind.UNKNOWN_ENTITY:
                return await self._store_tag(turn, tag, STATUS_UNKNOWN, ())
            return await self._defer_tag(turn, tag_key, body)
        await self._pacer.note_success()
        try:
            page = parse_tag_top_tracks(body)
        except LastFmReadError as error:  # el parser lanza `MALFORMED`
            return await self._defer_tag(turn, tag_key, error)
        _log_dropped(TAG_GET_TOP_TRACKS, page.dropped)
        return await self._store_tag(turn, tag, status_for(len(page.rows)), page.rows)

    async def _store_tag(
        self, turn: SignalTurn, tag: tuple[str, str], status: str, rows: Sequence[TagTopTrackRow]
    ) -> _Outcome:
        assert self._tag_store is not None
        tag_key, tag_name = tag
        next_due_at = next_due_for(status, self._clock(), self._jitter(), MAX_DUE_JITTER_FRACTION)
        try:
            await self._tag_store.record(tag_key, tag_name, status, rows, next_due_at=next_due_at)
        except StatementError as error:
            if not _is_data_error(error):
                raise
            logger.error("signals.tag_store_rejected_data (%s)", type(error).__name__)
            return await self._defer_tag(
                turn, tag_key, LastFmReadError(LastFmReadErrorKind.MALFORMED, TAG_GET_TOP_TRACKS)
            )
        self._tag_failures.pop(tag_key, None)
        return _Outcome.CONTINUE

    async def _defer_tag(self, turn: SignalTurn, tag_key: str, error: LastFmReadError) -> _Outcome:
        """Como `_defer_graph`: la caché no guarda fallos, así que se aplaza en memoria con el mismo plan."""
        failures = self._tag_failures.get(tag_key, 0)
        plan = plan_read_error(error, now=self._clock(), consecutive_failures=failures, jitter_fraction=self._jitter())
        if plan.counts_as_failure:
            self._tag_failures[tag_key] = failures + 1
        self._tag_deferred[tag_key] = plan.next_due_at
        await self._signal_gate(plan)
        logger.info(
            "signals.tag_read_failed user=%s error_kind=%s error_code=%s",
            turn.guard.user_id,
            error.kind.value,
            error.error_code,
        )
        return _Outcome.STOP_TURN if plan.ends_turn else _Outcome.CONTINUE

    async def _pending_durations(self, turn: SignalTurn, *, may_idle: bool = True) -> list[DurationRequest]:
        """Duraciones que pedir en este turno. Vacío: el usuario queda en reposo `DURATION_IDLE`.

        `may_idle` es falso si este turno pidió `top_tracks` del pool: sus duraciones aún no se habían podido calcular.
        """
        if self._duration_demand is None or self._duration_store is None:
            return []
        user_id = turn.guard.user_id
        now = self._clock()
        self._duration_deferred = {key: at for key, at in self._duration_deferred.items() if at > now}
        wanted = [] if self._graph_frozen else await self._duration_demand(user_id)
        pending = [request for request in wanted if request.key not in self._duration_deferred]
        if pending:
            self._duration_idle.pop(user_id, None)
        elif may_idle:
            # Sin esto el claim devolvería al usuario con demanda en cada ciclo para no pedir nada.
            self._duration_idle[user_id] = now + DURATION_IDLE
        return pending

    async def _read_duration(self, turn: SignalTurn, request: DurationRequest) -> _Outcome:
        """`track.getInfo` sin autocorrect (otra pista no es la pedida). Error 6 o sin duración: NULL guardado."""
        params = {"artist": request.artist_name, "track": request.title, "autocorrect": "0"}
        body = await self._call(GRAPH_PRIORITY, TRACK_GET_INFO, params)
        if body is None:
            return _Outcome.NO_PERMIT
        if isinstance(body, LastFmReadError):
            if body.kind is LastFmReadErrorKind.UNKNOWN_ENTITY:
                return await self._store_duration(turn, request, None)
            return await self._defer_duration(turn, request, body)
        await self._pacer.note_success()
        try:
            duration_s = parse_track_duration(body)
        except LastFmReadError as error:  # el parser lanza `MALFORMED`: sin fila, se aplaza
            return await self._defer_duration(turn, request, error)
        return await self._store_duration(turn, request, duration_s)

    async def _store_duration(self, turn: SignalTurn, request: DurationRequest, duration_s: int | None) -> _Outcome:
        assert self._duration_store is not None
        try:
            await self._duration_store.record_from_track_info(request.key, duration_s)
        except StatementError as error:
            if not _is_data_error(error):
                raise
            logger.error("signals.duration_store_rejected_data (%s)", type(error).__name__)
            return await self._defer_duration(
                turn, request, LastFmReadError(LastFmReadErrorKind.MALFORMED, TRACK_GET_INFO)
            )
        self._duration_failures.pop(request.key, None)
        return _Outcome.CONTINUE

    async def _defer_duration(self, turn: SignalTurn, request: DurationRequest, error: LastFmReadError) -> _Outcome:
        """Como `_defer_graph`: la caché no guarda fallos, así que se aplaza en memoria con el mismo plan."""
        failures = self._duration_failures.get(request.key, 0)
        plan = plan_read_error(error, now=self._clock(), consecutive_failures=failures, jitter_fraction=self._jitter())
        if plan.counts_as_failure:
            self._duration_failures[request.key] = failures + 1
        self._duration_deferred[request.key] = plan.next_due_at
        await self._signal_gate(plan)
        logger.info(
            "signals.duration_read_failed user=%s error_kind=%s error_code=%s",
            turn.guard.user_id,
            error.kind.value,
            error.error_code,
        )
        return _Outcome.STOP_TURN if plan.ends_turn else _Outcome.CONTINUE

    def _stalled_seeds(self) -> frozenset[str]:
        """Semillas con `GRAPH_STALLED_AFTER_FAILURES` fallos seguidos en algún tipo: el barrido ya no las espera."""
        return frozenset(key for (key, _kind), count in self._graph_failures.items() if count >= GRAPH_STALLED_AFTER_FAILURES)

    async def _read_graph(self, turn: SignalTurn, work: GraphWork) -> _Outcome:
        assert self._graph is not None
        method, params = graph_request(work)
        body = await self._call(GRAPH_PRIORITY, method, params)
        if body is None:
            return _Outcome.NO_PERMIT
        if isinstance(body, LastFmReadError):
            return await self._record_graph_error(turn.guard, work, body)
        await self._pacer.note_success()
        try:
            page = _parse_graph_page(work.kind, body)
        except LastFmReadError as error:  # los parsers lanzan `MALFORMED`
            return await self._record_graph_error(turn.guard, work, error)
        self._unknown_streak = 0
        _log_dropped(work.kind, page.dropped)
        if autocorrect_moved(work.seed.artist_key, page.queried_artist, page.row_artist_names):
            # Son datos de otro artista. Ni filas ni su nombre: se anota como desconocido (7 d).
            self._autocorrect_moved_count += 1
            logger.info("signals.autocorrect_moved kind=%s count=%d", work.kind, self._autocorrect_moved_count)
            next_due_at = next_due_for(STATUS_UNKNOWN, self._clock(), self._jitter(), MAX_DUE_JITTER_FRACTION)
            return await self._store_graph(turn.guard, work, STATUS_UNKNOWN, (), None, next_due_at)
        status = status_for(len(page.rows))
        next_due_at = next_due_for(status, self._clock(), self._jitter(), MAX_DUE_JITTER_FRACTION)
        return await self._store_graph(turn.guard, work, status, page.rows, page.queried_artist, next_due_at)

    async def _store_graph(
        self,
        guard: LinkGuard,
        work: GraphWork,
        status: str,
        rows: Sequence[Any],
        queried_name: str | None,
        next_due_at: datetime,
    ) -> _Outcome:
        """Guarda la lectura del grafo. Un valor que la base rechaza se aplaza en memoria."""
        assert self._graph is not None
        try:
            applied = await self._graph.record(
                guard,
                work,
                status,
                rows,
                queried_name=queried_name,
                next_due_at=next_due_at,
                retry_due_at=self._clock() + CONSERVED_RETRY,
            )
        except StatementError as error:
            if not _is_data_error(error):
                raise
            logger.error("signals.graph_store_rejected_data kind=%s (%s)", work.kind, type(error).__name__)
            method = graph_request(work)[0]
            return await self._defer_graph(guard, work, LastFmReadError(LastFmReadErrorKind.MALFORMED, method))
        self._graph_failures.pop((work.seed.artist_key, work.kind), None)
        return _Outcome.CONTINUE if applied else _Outcome.STOP_TURN

    async def _record_graph_error(self, guard: LinkGuard, work: GraphWork, error: LastFmReadError) -> _Outcome:
        """Error 6 se guarda como desconocido (7 d). El resto usa el plan de `user.*`, aplazado en memoria."""
        if is_unknown_artist(error):
            self._unknown_streak += 1
            if self._unknown_streak == UNKNOWN_STREAK_ALERT:
                logger.error("signals.artist_unknown_streak count=%d", self._unknown_streak)
            next_due_at = next_due_for(STATUS_UNKNOWN, self._clock(), self._jitter(), MAX_DUE_JITTER_FRACTION)
            return await self._store_graph(guard, work, STATUS_UNKNOWN, (), None, next_due_at)
        return await self._defer_graph(guard, work, error)

    async def _defer_graph(self, guard: LinkGuard, work: GraphWork, error: LastFmReadError) -> _Outcome:
        now = self._clock()
        key = (work.seed.artist_key, work.kind)
        failures = self._graph_failures.get(key, 0)
        # `min(6 h, 60 s · 2^(n-1))` por (artista, kind). Los 29 y los rechazos de instancia no suman.
        plan = plan_read_error(error, now=now, consecutive_failures=failures, jitter_fraction=self._jitter())
        if plan.counts_as_failure:
            self._graph_failures[key] = failures + 1
        # La caché no guarda fallos: sin este aplazamiento el siguiente turno repetiría la misma petición.
        self._graph_deferred[key] = plan.next_due_at
        await self._signal_gate(plan)
        logger.info(
            "signals.graph_read_failed user=%s kind=%s error_kind=%s error_code=%s",
            guard.user_id,
            work.kind,
            error.kind.value,
            error.error_code,
        )
        return _Outcome.STOP_TURN if plan.ends_turn else _Outcome.CONTINUE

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
            loved = parse_loved_tracks(body)
            _log_dropped(signal, loved.dropped)
            write = await self._signals.merge_loved_incremental(
                guard, loved_rows(loved.rows), now=now, next_due_at=next_due_at
            )
            return write.applied
        if signal == LOVED_FULL:
            assert sweep_pass is not None
            loved = parse_loved_tracks(body)
            _log_dropped(signal, loved.dropped)
            # Sin `@attr` no se sabe si es la última página, y cerrar borraría lo no visto.
            if loved.total is None or loved.total_pages is None:
                raise LastFmReadError(LastFmReadErrorKind.MALFORMED, "user.getLovedTracks")
            sweep = await self._signals.record_loved_page(
                guard,
                sweep_pass=sweep_pass,
                page=page,
                total_pages=loved.total_pages,
                total=loved.total,
                dropped=loved.dropped,
                rows=loved_rows(loved.rows),
                now=now,
                next_due_at=next_due_at,
            )
            if sweep.sweep_finished and not sweep.was_complete:
                logger.warning(
                    "signals.loved_sweep_not_deleted user=%s page=%d total=%d", guard.user_id, page, loved.total
                )
            return sweep.applied
        if signal == RECENT:
            recent = parse_recent_tracks(body)
            _log_dropped(signal, recent.dropped)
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
        _log_dropped(signal, page_read.dropped)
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
        await self._announce_loved_read(guard, due.signal)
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
            if plan.gate_error_code == CODE_PRO_REQUIRED:
                await self._gate.record_pro_required()
                return
            await self._gate.record_auth_failure(
                LastFmError(LastFmErrorKind.UNAVAILABLE, plan.gate_error_code, Delivery.REJECTED)
            )
        except Exception as error:  # noqa: BLE001 - el fallo de la señal ya está anotado
            logger.error("signals.gate_signal_failed code=%s (%s)", plan.gate_error_code, type(error).__name__)

def _is_data_error(error: StatementError) -> bool:
    """Datos que la base rechaza. Caída de base, SQL mal hecho y demás defectos siguen subiendo."""
    if isinstance(error, (DataError, IntegrityError)):
        return not error.connection_invalidated
    if not isinstance(error, DBAPIError):
        # `StatementError` a secas: sólo un fallo al codificar un parámetro culpa a los datos; una bind
        # ausente (`InvalidRequestError`) es un defecto de programación y sube.
        return isinstance(error.orig, (UnicodeError, ValueError, OverflowError, TypeError))
    # asyncpg rechaza en el cliente un valor fuera de rango (p. ej. int4) con su `DataError` (sqlstate 22xxx),
    # que SQLAlchemy no traduce a su `DataError`: llega como `DBAPIError` genérico y ese error de causa.
    return isinstance(error.orig.__cause__, asyncpg.exceptions.DataError) and not error.connection_invalidated


class _Outcome(Enum):
    """Qué hace el turno tras una lectura."""

    CONTINUE = "continue"
    NO_PERMIT = "no_permit"
    STOP_TURN = "stop_turn"
