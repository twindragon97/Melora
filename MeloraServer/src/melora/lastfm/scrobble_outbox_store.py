"""SQL del outbox de scrobbling (M22 S6b, spec m22 §5): turno, reclamar, aplicar y barrer.

Qué hacer con cada fila lo decide `scrobble_outcome.py`; aquí sólo se escribe. Sin bucle de worker
(S6c), sin Last.fm y sin descifrar: la `sk` sale cifrada y se descifra fuera de la transacción.
Se usa con el motor del worker, que no ve `listen`, `track_like` ni el catálogo.

Ninguna sentencia de este módulo lleva una fila a `pending` desde `unconfirmed`: eso es sólo
`POST …/scrobbles/retry`. El vínculo sólo pasa a `auth_error` por `mark_link_auth_error` (S8a).
Nada de lo que se registra incluye nombres ni la `sk`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncConnection

from melora.lastfm.scrobble_outcome import BatchPlan, BatchRow, OutboxState, RowPlan

logger = logging.getLogger(__name__)

MAX_BATCH_SIZE = 50
SENDING_RECOVERY_SECONDS = 120
_NIL_USER = uuid.UUID(int=0)
_TERMINAL_STATES = frozenset({OutboxState.ACCEPTED, OutboxState.IGNORED, OutboxState.DROPPED})
# Lo que S13 anunciará al cliente (spec §5): el resto de transiciones no cambia lo que se ve.
_ANNOUNCED_STATES = frozenset({OutboxState.ACCEPTED, OutboxState.UNCONFIRMED, OutboxState.DROPPED})

ChangeListener = Callable[[uuid.UUID], Awaitable[None]]

# El turno es de quien tiene vínculo `linked`, ninguna fila `sending` y la `pending` más antigua
# ya vencida. `ORDER BY (user_id <= :after)` da la vuelta al cursor.
_NEXT_USER_WITH_TURN = text(
    "SELECT l.user_id FROM lastfm_link l "
    "WHERE l.status = 'linked' "
    "AND NOT EXISTS (SELECT 1 FROM scrobble_outbox s WHERE s.user_id = l.user_id AND s.state = 'sending') "
    "AND (SELECT o.next_attempt_at FROM scrobble_outbox o "
    "     WHERE o.user_id = l.user_id AND o.state = 'pending' "
    "     ORDER BY o.timestamp_utc, o.id LIMIT 1) <= now() "
    "ORDER BY (l.user_id <= :after), l.user_id LIMIT 1"
)
# Excluye a otro worker durante el reclamo: con `FOR SHARE` los dos veían «sin `sending`» y el segundo
# reclamaba las filas 51-100, dos lotes en vuelo (DM-12). `SKIP LOCKED`: quien no lo consigue pierde
# este turno, igual que si encolar tuviera la fila en ese instante.
_LOCK_LINK = text(
    "SELECT linked_at, session_key_ciphertext, session_key_key_version, now() AS claim "
    "FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' FOR NO KEY UPDATE SKIP LOCKED"
)
_HAS_SENDING = text("SELECT 1 FROM scrobble_outbox WHERE user_id = :user_id AND state = 'sending' LIMIT 1")
_DROP_EXPIRED = text(
    "UPDATE scrobble_outbox SET state = 'dropped', drop_reason = 'expired', resolved_at = now(), "
    "artist = NULL, track = NULL, album = NULL, duration_s = NULL "
    "WHERE user_id = :user_id AND state = 'pending' "
    "AND now() - timestamp_utc > make_interval(secs => CAST(:window_seconds AS double precision))"
)
_SELECT_CANDIDATES = text(
    "SELECT id, artist, track, album, duration_s, attempts, "
    "CAST(floor(extract(epoch FROM timestamp_utc)) AS bigint) AS unix_seconds, "
    "next_attempt_at <= now() AS is_due "
    "FROM scrobble_outbox WHERE user_id = :user_id AND state = 'pending' "
    "ORDER BY timestamp_utc, id LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_MARK_SENDING = text(
    "UPDATE scrobble_outbox SET state = 'sending', claimed_at = :claim WHERE id = ANY(:ids)"
)
# Un `UPDATE` por fila porque cada una lleva valores distintos. La guarda es la del spec §5.
_APPLY_ROW = text(
    "UPDATE scrobble_outbox SET state = :state, attempts = :attempts, claimed_at = NULL, "
    "next_attempt_at = COALESCE(CAST(:next_attempt_at AS timestamptz), next_attempt_at), "
    "ignored_code = CAST(:ignored_code AS integer), drop_reason = CAST(:drop_reason AS text), "
    "resolved_at = CASE WHEN :is_terminal THEN now() ELSE NULL END, "
    "artist = CASE WHEN :is_terminal THEN NULL ELSE artist END, "
    "track = CASE WHEN :is_terminal THEN NULL ELSE track END, "
    "album = CASE WHEN :is_terminal THEN NULL ELSE album END, "
    "duration_s = CASE WHEN :is_terminal THEN NULL ELSE duration_s END "
    "WHERE id = :row_id AND user_id = :user_id AND state = 'sending' AND claimed_at = :claim"
)
# `GREATEST`: una pausa nunca adelanta una fila que ya espera más.
_PAUSE_PENDING = text(
    "UPDATE scrobble_outbox SET next_attempt_at = GREATEST(next_attempt_at, :until) "
    "WHERE user_id = :user_id AND state = 'pending'"
)
# La guarda es `linked_at`, no el `claim`: si el usuario revinculó mientras el lote volaba, el 9 era de
# la `sk` vieja y el vínculo nuevo no se toca (ADR-0034, R-1).
_MARK_AUTH_ERROR = text(
    "UPDATE lastfm_link SET status = 'auth_error', status_changed_at = now() "
    "WHERE user_id = :user_id AND status = 'linked' AND linked_at = :linked_at"
)
_SWEEP_SENDING = text(
    "UPDATE scrobble_outbox SET state = 'unconfirmed', claimed_at = NULL "
    "WHERE state = 'sending' "
    "AND claimed_at < now() - make_interval(secs => CAST(:recovery_seconds AS double precision)) "
    "RETURNING user_id"
)

# Purga (S7). Una fila fuera de ventana pasa a lápida; `unconfirmed` nunca vuelve a `pending`.
# `SKIP LOCKED`: una fila que otro worker está reclamando o aplicando se deja para la pasada siguiente.
_EXPIRE_BY_WINDOW = text(
    "UPDATE scrobble_outbox SET state = 'dropped', resolved_at = now(), claimed_at = NULL, "
    "drop_reason = CASE state WHEN 'pending' THEN 'expired' ELSE 'unconfirmed_expired' END, "
    "artist = NULL, track = NULL, album = NULL, duration_s = NULL "
    "WHERE id IN ("
    "  SELECT id FROM scrobble_outbox WHERE state IN ('pending', 'unconfirmed') "
    "  AND now() - timestamp_utc > make_interval(secs => CAST(:window_seconds AS double precision)) "
    "  ORDER BY timestamp_utc, id LIMIT :batch_size FOR UPDATE SKIP LOCKED"
    ") RETURNING user_id, drop_reason"
)
# El rango se calcula entre todas las `accepted` del usuario, no sólo entre las vencidas: así quedan
# siempre las 3 últimas (D-294.6). El ADR 0034 dice «entre las vencidas», que dejaría borrar las 3
# últimas cuando todas vencen a la vez; gana «las 3 últimas no se purgan».
_DELETE_OLD_TERMINALS = text(
    "WITH accepted_rank AS ("
    "  SELECT id, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY timestamp_utc DESC, id DESC) AS position "
    "  FROM scrobble_outbox WHERE state = 'accepted'"
    ") "
    "DELETE FROM scrobble_outbox WHERE id IN ("
    "  SELECT o.id FROM scrobble_outbox o LEFT JOIN accepted_rank r ON r.id = o.id "
    "  WHERE o.state IN ('accepted', 'ignored', 'dropped') "
    "  AND o.resolved_at < now() - make_interval(secs => CAST(:retention_seconds AS double precision)) "
    "  AND (o.state <> 'accepted' OR r.position > :keep_accepted) "
    "  ORDER BY o.resolved_at, o.id LIMIT :batch_size FOR UPDATE OF o SKIP LOCKED"
    ") RETURNING state"
)


@dataclass(frozen=True)
class ClaimedRow:
    row_id: uuid.UUID
    timestamp: str  # segundos Unix como cadena: lo que se envía y con lo que se casa la respuesta
    artist: str
    track: str
    album: str | None
    duration_s: int | None
    attempts: int


@dataclass(frozen=True)
class ClaimedBatch:
    user_id: uuid.UUID
    claim: datetime  # el `claimed_at` de todas las filas; `apply_plan` lo exige idéntico
    rows: tuple[ClaimedRow, ...]
    linked_at: datetime
    session_key_ciphertext: bytes
    session_key_key_version: int

    @property
    def batch_rows(self) -> tuple[BatchRow, ...]:
        return tuple(BatchRow(row.row_id, row.timestamp, row.attempts) for row in self.rows)


class ScrobbleOutboxStore:
    def __init__(self, engine: AsyncEngine, *, on_changed: ChangeListener | None = None) -> None:
        self._engine = engine
        self._on_changed = on_changed

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        async with self._engine.connect() as connection:
            result = await connection.execute(_NEXT_USER_WITH_TURN, {"after": after or _NIL_USER})
            return result.scalar_one_or_none()

    async def claim_batch(self, user_id: uuid.UUID, *, window: timedelta) -> ClaimedBatch | None:
        """Descarta lo caducado y reclama hasta 50 filas; `None` si no hay nada que enviar."""
        expired_any = False
        async with self._engine.begin() as connection:
            link = (await connection.execute(_LOCK_LINK, {"user_id": user_id})).mappings().first()
            if link is None or await _has_sending(connection, user_id):
                return None
            dropped = await connection.execute(
                _DROP_EXPIRED, {"user_id": user_id, "window_seconds": window.total_seconds()}
            )
            expired_any = dropped.rowcount > 0
            rows = await _select_batch(connection, user_id)
            if rows:
                await connection.execute(
                    _MARK_SENDING, {"claim": link["claim"], "ids": [row.row_id for row in rows]}
                )
        if expired_any:
            await self._announce(user_id)
        if not rows:
            return None
        return ClaimedBatch(
            user_id=user_id,
            claim=link["claim"],
            rows=rows,
            linked_at=link["linked_at"],
            session_key_ciphertext=bytes(link["session_key_ciphertext"]),
            session_key_key_version=link["session_key_key_version"],
        )

    async def apply_plan(self, user_id: uuid.UUID, claim: datetime, plan: BatchPlan) -> int:
        """Escribe el plan sobre las filas aún `sending` con ese `claim`; devuelve cuántas cambió.

        La pausa sólo se aplica si alguna fila cambió: con un `claim` viejo (otra cuenta, barrido)
        el plan describe un lote que ya no es de nadie y no debe frenar a las `pending` de ahora.
        """
        changed: list[RowPlan] = []
        async with self._engine.begin() as connection:
            for row_plan in plan.rows:
                result = await connection.execute(_APPLY_ROW, _row_parameters(user_id, claim, row_plan))
                if result.rowcount > 0:
                    changed.append(row_plan)
            if changed and plan.pause_pending_until is not None:
                await connection.execute(
                    _PAUSE_PENDING, {"user_id": user_id, "until": plan.pause_pending_until}
                )
        if any(row_plan.state in _ANNOUNCED_STATES for row_plan in changed):
            await self._announce(user_id)
        return len(changed)

    async def mark_link_auth_error(self, user_id: uuid.UUID, linked_at: datetime) -> bool:
        """Pasa el vínculo a `auth_error` si sigue siendo el que se reclamó; `True` si cambió."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_MARK_AUTH_ERROR, {"user_id": user_id, "linked_at": linked_at})
            return result.rowcount > 0

    async def sweep_stale_sending(self, *, recovery_seconds: int = SENDING_RECOVERY_SECONDS) -> int:
        """`sending` caducadas a `unconfirmed` (pudieron llegar: nunca vuelven solas a `pending`)."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_SWEEP_SENDING, {"recovery_seconds": recovery_seconds})
            user_ids = [row[0] for row in result.all()]
        for user_id in dict.fromkeys(user_ids):
            await self._announce(user_id)
        return len(user_ids)

    async def expire_by_window(self, *, window: timedelta, batch_size: int) -> dict[str, int]:
        """Un lote de `pending`/`unconfirmed` fuera de ventana a `dropped`; cuenta por motivo."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _EXPIRE_BY_WINDOW, {"window_seconds": window.total_seconds(), "batch_size": batch_size}
            )
            rows = result.all()
        counts: dict[str, int] = {}
        for _, reason in rows:
            counts[reason] = counts.get(reason, 0) + 1
        for user_id in dict.fromkeys(user_id for user_id, _ in rows):
            await self._announce(user_id)
        return counts

    async def delete_old_terminals(
        self, *, retention: timedelta, keep_accepted: int, batch_size: int
    ) -> dict[str, int]:
        """Un lote de lápidas más viejas que la retención; cuenta por estado. No se anuncia."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _DELETE_OLD_TERMINALS,
                {
                    "retention_seconds": retention.total_seconds(),
                    "keep_accepted": keep_accepted,
                    "batch_size": batch_size,
                },
            )
            states = [row[0] for row in result.all()]
        counts: dict[str, int] = {}
        for state in states:
            counts[state] = counts.get(state, 0) + 1
        return counts

    async def _announce(self, user_id: uuid.UUID) -> None:
        if self._on_changed is None:
            return
        try:
            await self._on_changed(user_id)
        except Exception as error:  # noqa: BLE001 - el aviso es accesorio; que falle no deshace lo confirmado
            # Sólo el tipo: un traceback de SQL arrastra parámetros.
            logger.warning("scrobble outbox: fallo al avisar del cambio (%s)", type(error).__name__)


async def _has_sending(connection: AsyncConnection, user_id: uuid.UUID) -> bool:
    return (await connection.execute(_HAS_SENDING, {"user_id": user_id})).first() is not None


async def _select_batch(connection: AsyncConnection, user_id: uuid.UUID) -> tuple[ClaimedRow, ...]:
    candidates = (
        await connection.execute(_SELECT_CANDIDATES, {"user_id": user_id, "limit": MAX_BATCH_SIZE})
    ).mappings().all()
    batch: list[ClaimedRow] = []
    seen_seconds: set[int] = set()
    for candidate in candidates:
        # Dos escuchas en el mismo segundo no se distinguirían al casar la respuesta: el lote se
        # cierra antes de la segunda y ésta va en el turno siguiente.
        if not candidate["is_due"] or candidate["unix_seconds"] in seen_seconds:
            break
        seen_seconds.add(candidate["unix_seconds"])
        batch.append(
            ClaimedRow(
                row_id=candidate["id"],
                timestamp=str(candidate["unix_seconds"]),
                artist=candidate["artist"],
                track=candidate["track"],
                album=candidate["album"],
                duration_s=candidate["duration_s"],
                attempts=candidate["attempts"],
            )
        )
    return tuple(batch)


def _row_parameters(user_id: uuid.UUID, claim: datetime, row_plan: RowPlan) -> dict[str, object]:
    # `RowPlan` de `accepted` trae `ignored_code=0`: el CHECK de la columna lo prohíbe, queda NULL.
    is_ignored = row_plan.state is OutboxState.IGNORED
    return {
        "row_id": row_plan.row_id,
        "user_id": user_id,
        "claim": claim,
        "state": row_plan.state.value,
        "attempts": row_plan.attempts,
        "next_attempt_at": row_plan.next_attempt_at,
        "ignored_code": row_plan.ignored_code if is_ignored else None,
        "drop_reason": row_plan.drop_reason.value if row_plan.drop_reason is not None else None,
        "is_terminal": row_plan.state in _TERMINAL_STATES,
    }
