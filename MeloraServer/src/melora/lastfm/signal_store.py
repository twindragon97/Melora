"""SQL de las señales de Last.fm (M23a S6, spec m23a-signals §3, §4, §6, §9).

La decisión de qué se reemplaza está en `signal_policy.py`. Aquí, las sentencias y una regla de
aislamiento: toda escritura abre su transacción tomando `lastfm_link FOR SHARE` y exige que el vínculo
siga `linked` con la clave de usuario con la que se leyó. Si no, **descarta** lo leído: serializa con el
`FOR UPDATE` de `unlink` y evita guardar datos de una cuenta ya desvinculada o de otra. Todo va por
`user_id`. Sin registros: no hay nada aquí que deba salir a un log.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.signal_policy import (
    INCOMPLETE_SWEEP_RETRY,
    MAX_LOVED_SWEEP_PAGES,
    REPLACEABLE_SIGNALS,
    SignalRow,
    decide_replacement,
    loved_drops_exceed_tolerance,
    loved_sweep_may_delete,
)

_LOVED_FULL = "loved_full"
_LOVED_INCREMENTAL = "loved_incremental"

_LOCK_LINK = text(
    "SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' "
    "AND lastfm_username_key = :username_key FOR SHARE"
)
_SELECT_SYNC = text(
    "SELECT consecutive_empty, current_pass, page_cursor, observed_total FROM lastfm_signal_sync "
    "WHERE user_id = :user_id AND signal = :signal FOR UPDATE"
)
_HAS_DATA = text(
    "SELECT EXISTS (SELECT 1 FROM personalization_signal WHERE user_id = :user_id "
    "AND kind = ANY(:kinds) AND period = :period)"
)
_DELETE_PERIOD = text(
    "DELETE FROM personalization_signal WHERE user_id = :user_id AND kind = ANY(:kinds) AND period = :period"
)
_INSERT_ROW = text(
    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, title, "
    "playcount, rank, event_at, seen_pass, normalizer_version) VALUES (:user_id, :kind, :period, "
    ":artist_key, :title_key, :artist_name, :title, :playcount, :rank, :event_at, 0, :version)"
)
# Un amado ya conocido sólo refresca su fecha y marca de barrido; `GREATEST` evita retroceder la marca.
_UPSERT_LOVED = text(
    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, title, "
    "event_at, seen_pass, normalizer_version) VALUES (:user_id, 'loved', '', :artist_key, :title_key, "
    ":artist_name, :title, :event_at, :seen_pass, :version) "
    "ON CONFLICT (user_id, kind, period, artist_key, title_key) DO UPDATE SET "
    "artist_name = EXCLUDED.artist_name, title = EXCLUDED.title, event_at = EXCLUDED.event_at, "
    "seen_pass = GREATEST(personalization_signal.seen_pass, EXCLUDED.seen_pass), "
    "normalizer_version = EXCLUDED.normalizer_version"
)
_HAS_UNSEEN = text(
    "SELECT EXISTS (SELECT 1 FROM personalization_signal WHERE user_id = :user_id AND kind = 'loved' "
    "AND seen_pass < :pass_number)"
)
_DELETE_UNSEEN = text(
    "DELETE FROM personalization_signal WHERE user_id = :user_id AND kind = 'loved' AND seen_pass < :pass_number"
)
_START_SWEEP = text(
    "UPDATE lastfm_signal_sync SET current_pass = current_pass + 1, page_cursor = 1, observed_total = 0 "
    "WHERE user_id = :user_id AND signal = 'loved_full' RETURNING current_pass"
)
_ADVANCE_SWEEP = text(
    "UPDATE lastfm_signal_sync SET page_cursor = :next_page, "
    "observed_total = COALESCE(observed_total, 0) + CAST(:rows_read AS integer) "
    "WHERE user_id = :user_id AND signal = 'loved_full'"
)
_CURRENT_LOVED_PASS = text(
    "SELECT current_pass FROM lastfm_signal_sync WHERE user_id = :user_id AND signal = 'loved_full'"
)
_ENSURE_SYNC = text(
    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at) VALUES (:user_id, :signal, :next_due_at) "
    "ON CONFLICT (user_id, signal) DO NOTHING"
)
_RECORD_READ = text(
    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_success_at, last_outcome, "
    "consecutive_empty, observed_total) VALUES (:user_id, :signal, :next_due_at, :now, :outcome, "
    ":consecutive_empty, :observed_total) "
    "ON CONFLICT (user_id, signal) DO UPDATE SET next_due_at = EXCLUDED.next_due_at, "
    "last_success_at = EXCLUDED.last_success_at, last_outcome = EXCLUDED.last_outcome, "
    "consecutive_failures = 0, failing_since = NULL, consecutive_empty = EXCLUDED.consecutive_empty, "
    "observed_total = COALESCE(EXCLUDED.observed_total, lastfm_signal_sync.observed_total), "
    "page_cursor = NULL"
)
# Un fallo nunca toca los datos ni `consecutive_empty`: un error no cuenta como vacío (DM-7).
_RECORD_FAILURE = text(
    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_outcome, consecutive_failures, "
    "failing_since) VALUES (:user_id, :signal, :next_due_at, :outcome, :failure_increment, "
    "CASE WHEN CAST(:failure_increment AS integer) > 0 OR CAST(:outcome AS text) = 'unknown_user' "
    "THEN CAST(:now AS timestamptz) END) "
    "ON CONFLICT (user_id, signal) DO UPDATE SET next_due_at = EXCLUDED.next_due_at, "
    "last_outcome = EXCLUDED.last_outcome, "
    "consecutive_failures = lastfm_signal_sync.consecutive_failures + :failure_increment, "
    # La gracia de `unknown_user` cuenta desde su primer `unknown_user`, no desde un fallo de red anterior.
    "failing_since = CASE WHEN EXCLUDED.last_outcome = 'unknown_user' "
    "AND lastfm_signal_sync.last_outcome IS DISTINCT FROM 'unknown_user' THEN EXCLUDED.failing_since "
    "ELSE COALESCE(lastfm_signal_sync.failing_since, EXCLUDED.failing_since) END"
)


@dataclass(frozen=True, slots=True)
class LinkGuard:
    """La cuenta con la que se leyó: `lastfm_username_key` capturada al empezar el trabajo."""

    user_id: UUID
    username_key: str


@dataclass(frozen=True, slots=True)
class SignalWrite:
    #: `False`: el vínculo cambió durante la lectura y no se guardó nada.
    applied: bool
    outcome: str | None = None
    #: `True` si las filas guardadas se sustituyeron por las leídas.
    replaced: bool = False


@dataclass(frozen=True, slots=True)
class LovedPageWrite:
    applied: bool
    #: `True` si era la última página del barrido, que se cerró en la misma transacción.
    sweep_finished: bool = False
    replaced: bool = False
    #: `False`: se cerró sin borrar porque lo leído no cuadró con el total o se llegó al tope (CF2).
    was_complete: bool = True


DISCARDED = SignalWrite(applied=False)


class PostgresSignalStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def replace_signal(
        self,
        guard: LinkGuard,
        signal: str,
        rows: Sequence[SignalRow],
        *,
        now: datetime,
        next_due_at: datetime,
        observed_total: int | None = None,
    ) -> SignalWrite:
        """Reemplaza de forma atómica las filas de `signal` (top_*, recent) por las leídas."""
        targets = REPLACEABLE_SIGNALS[signal]
        kinds = [kind for kind, _ in targets]
        period = targets[0][1]
        async with self._engine.begin() as connection:
            if not await _link_unchanged(connection, guard):
                return DISCARDED
            consecutive_empty = await _consecutive_empty(connection, guard, signal)
            has_previous = (
                await connection.execute(_HAS_DATA, {"user_id": guard.user_id, "kinds": kinds, "period": period})
            ).scalar_one()
            decision = decide_replacement(len(rows), has_previous, consecutive_empty)
            if decision.replace:
                await connection.execute(
                    _DELETE_PERIOD, {"user_id": guard.user_id, "kinds": kinds, "period": period}
                )
                if rows:
                    await connection.execute(_INSERT_ROW, [_row_params(guard, row) for row in rows])
            due = now + decision.retry_after if decision.retry_after is not None else next_due_at
            # CF6: un vacío que conserva las filas conserva también su total; sólo el que reemplaza lo pone a 0.
            kept_rows = has_previous and not decision.replace
            await _record_read(
                connection,
                guard,
                signal,
                decision.outcome,
                decision.consecutive_empty,
                now,
                due,
                None if kept_rows else observed_total,
            )
            return SignalWrite(True, decision.outcome, decision.replace)

    async def merge_loved_incremental(
        self,
        guard: LinkGuard,
        rows: Sequence[SignalRow],
        *,
        now: datetime,
        next_due_at: datetime,
    ) -> SignalWrite:
        """Altas de la página 1. Nunca borra: lo quitado lo detecta el barrido completo."""
        async with self._engine.begin() as connection:
            if not await _link_unchanged(connection, guard):
                return DISCARDED
            # La marca del barrido en curso (o el último) protege las altas de que el cierre las tome por no vistas.
            sweep_pass = await _loved_pass(connection, guard)
            await _upsert_loved(connection, guard, rows, sweep_pass)
            outcome = "ok" if rows else "empty"
            await _ensure_sync(connection, guard, _LOVED_INCREMENTAL, next_due_at)
            await _record_read(
                connection, guard, _LOVED_INCREMENTAL, outcome, 0 if rows else 1, now, next_due_at, None
            )
            return SignalWrite(True, outcome, False)

    async def start_loved_sweep(self, guard: LinkGuard, *, next_due_at: datetime) -> int | None:
        """Abre un barrido nuevo y devuelve su número de pasada; `None` si el vínculo cambió."""
        async with self._engine.begin() as connection:
            if not await _link_unchanged(connection, guard):
                return None
            await _ensure_sync(connection, guard, _LOVED_FULL, next_due_at)
            return (await connection.execute(_START_SWEEP, {"user_id": guard.user_id})).scalar_one()

    async def record_loved_page(
        self,
        guard: LinkGuard,
        *,
        sweep_pass: int,
        page: int,
        total_pages: int,
        total: int,
        dropped: int = 0,
        rows: Sequence[SignalRow],
        now: datetime,
        next_due_at: datetime,
    ) -> LovedPageWrite:
        """Marca las filas de la página con la pasada. En la última, cierra: borra las no vistas.

        CF2: `total` y `total_pages` son los de *esta* respuesta (el lector rechaza una sin `@attr`).
        Borra sólo si lo leído cuadra con `total` (`loved_sweep_may_delete`); con el tope de páginas
        o una lectura que no cuadra, cierra sin borrar. No se guarda el `total` de la primera página
        (`observed_total` ya acumula las filas leídas): se usa el de la última, y un cambio a mitad
        de barrido cae dentro de la tolerancia o impide borrar.
        """
        async with self._engine.begin() as connection:
            if not await _link_unchanged(connection, guard):
                return LovedPageWrite(False)
            sync = (
                await connection.execute(_SELECT_SYNC, {"user_id": guard.user_id, "signal": _LOVED_FULL})
            ).mappings().first()
            # Un barrido más nuevo, o una página repetida: lo leído ya no corresponde.
            if sync is None or sync["current_pass"] != sweep_pass or sync["page_cursor"] != page:
                return LovedPageWrite(False)
            await _upsert_loved(connection, guard, rows, sweep_pass)
            is_last = page >= total_pages
            is_capped = not is_last and page >= MAX_LOVED_SWEEP_PAGES
            # CF13: sin columna para acumular lo descartado, se juzga por página y el exceso cierra el
            # barrido ya (sin borrar): así no hace falta recordarlo hasta la última página. Sobre lo que
            # trae la página, no sobre `total`: en una cuenta grande el 1 % del total admitiría media
            # página descartada en cada una.
            has_excess_drops = loved_drops_exceed_tolerance(dropped, len(rows) + dropped)
            if not is_last and not is_capped and not has_excess_drops:
                await connection.execute(
                    _ADVANCE_SWEEP, {"user_id": guard.user_id, "next_page": page + 1, "rows_read": len(rows) + dropped}
                )
                return LovedPageWrite(True)
            # Se cuenta lo que leyó el barrido, no lo marcado: un alta incremental también lleva la marca.
            # Las filas descartadas por hostiles cuentan: el `total` de Last.fm las incluye.
            rows_read = (sync["observed_total"] or 0) + len(rows) + dropped
            # CF12: cero leídas con `total` positivo se contradice; cierra sin borrar.
            is_contradiction = rows_read == 0 and total > 0
            is_complete = (
                is_last
                and not is_contradiction
                and not has_excess_drops
                and loved_sweep_may_delete(rows_read, total)
            )
            # Repetir no arregla un exceso de descartadas: plazo normal en vez de 24 h.
            incomplete_due = next_due_at if has_excess_drops else now + INCOMPLETE_SWEEP_RETRY
            replaced = await _finish_sweep(
                connection,
                guard,
                sweep_pass,
                rows_read,
                is_complete,
                is_contradiction,
                sync["consecutive_empty"],
                now,
                next_due_at,
                incomplete_due,
            )
            was_complete = is_complete or (rows_read == 0 and not is_contradiction)
            return LovedPageWrite(True, sweep_finished=True, replaced=replaced, was_complete=was_complete)

    async def record_failure(
        self,
        guard: LinkGuard,
        signal: str,
        outcome: str,
        *,
        now: datetime,
        next_due_at: datetime,
        counts_as_failure: bool = True,
    ) -> SignalWrite:
        """Error, malformado o red: sólo el estado de la señal. Los datos y `consecutive_empty` no se tocan."""
        async with self._engine.begin() as connection:
            if not await _link_unchanged(connection, guard):
                return DISCARDED
            await connection.execute(
                _RECORD_FAILURE,
                {
                    "user_id": guard.user_id,
                    "signal": signal,
                    "next_due_at": next_due_at,
                    "outcome": outcome,
                    "failure_increment": 1 if counts_as_failure else 0,
                    "now": now,
                },
            )
            return SignalWrite(True, outcome, False)


async def _link_unchanged(connection: AsyncConnection, guard: LinkGuard) -> bool:
    result = await connection.execute(
        _LOCK_LINK, {"user_id": guard.user_id, "username_key": guard.username_key}
    )
    return result.first() is not None


async def _consecutive_empty(connection: AsyncConnection, guard: LinkGuard, signal: str) -> int:
    row = (
        await connection.execute(_SELECT_SYNC, {"user_id": guard.user_id, "signal": signal})
    ).mappings().first()
    return 0 if row is None else row["consecutive_empty"]


async def _loved_pass(connection: AsyncConnection, guard: LinkGuard) -> int:
    value = (await connection.execute(_CURRENT_LOVED_PASS, {"user_id": guard.user_id})).scalar_one_or_none()
    return value or 0


async def _ensure_sync(connection: AsyncConnection, guard: LinkGuard, signal: str, next_due_at: datetime) -> None:
    await connection.execute(
        _ENSURE_SYNC, {"user_id": guard.user_id, "signal": signal, "next_due_at": next_due_at}
    )


async def _record_read(
    connection: AsyncConnection,
    guard: LinkGuard,
    signal: str,
    outcome: str,
    consecutive_empty: int,
    now: datetime,
    next_due_at: datetime,
    observed_total: int | None,
) -> None:
    await connection.execute(
        _RECORD_READ,
        {
            "user_id": guard.user_id,
            "signal": signal,
            "next_due_at": next_due_at,
            "now": now,
            "outcome": outcome,
            "consecutive_empty": consecutive_empty,
            "observed_total": observed_total,
        },
    )


async def _upsert_loved(
    connection: AsyncConnection, guard: LinkGuard, rows: Sequence[SignalRow], sweep_pass: int
) -> None:
    if not rows:
        return
    await connection.execute(
        _UPSERT_LOVED,
        [
            {
                "user_id": guard.user_id,
                "artist_key": row.artist_key,
                "title_key": row.title_key,
                "artist_name": row.artist_name,
                "title": row.title,
                "event_at": row.event_at,
                "seen_pass": sweep_pass,
                "version": NORMALIZER_VERSION,
            }
            for row in rows
        ],
    )


async def _finish_sweep(
    connection: AsyncConnection,
    guard: LinkGuard,
    sweep_pass: int,
    rows_read: int,
    is_complete: bool,
    is_contradiction: bool,
    consecutive_empty: int,
    now: datetime,
    next_due_at: datetime,
    incomplete_due: datetime,
) -> bool:
    """Cierra el barrido. Un barrido que no leyó ninguna fila, sobre amados previos, sigue la regla DM-7.

    Con filas leídas pero `is_complete` falso (CF2) cierra sin borrar y vuelve pronto.
    """
    params = {"user_id": guard.user_id, "pass_number": sweep_pass}
    if is_contradiction or (rows_read > 0 and not is_complete):
        await _record_read(
            connection, guard, _LOVED_FULL, "malformed", consecutive_empty, now, incomplete_due, rows_read
        )
        return False
    has_unseen = (await connection.execute(_HAS_UNSEEN, params)).scalar_one()
    decision = decide_replacement(rows_read, has_unseen, consecutive_empty)
    if decision.replace:
        await connection.execute(_DELETE_UNSEEN, params)
    due = now + decision.retry_after if decision.retry_after is not None else next_due_at
    await _record_read(connection, guard, _LOVED_FULL, decision.outcome, decision.consecutive_empty, now, due, rows_read)
    return decision.replace and has_unseen


def _row_params(guard: LinkGuard, row: SignalRow) -> dict[str, object]:
    return {
        "user_id": guard.user_id,
        "kind": row.kind,
        "period": row.period,
        "artist_key": row.artist_key,
        "title_key": row.title_key,
        "artist_name": row.artist_name,
        "title": row.title,
        "playcount": row.playcount,
        "rank": row.rank,
        "event_at": row.event_at,
        "version": NORMALIZER_VERSION,
    }
