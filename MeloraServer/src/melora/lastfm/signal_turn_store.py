"""SQL de la selección de turnos de señales (M23a S7, spec m23a-signals §5.1, DM-13).

El turno se reclama en una transacción corta que fija `last_turn_at`: el usuario pasa al final de la
cola aunque el turno se quede sin ficha, y `SKIP LOCKED` evita que dos workers reclamen a la vez al mismo
usuario. Nada se mantiene abierto durante las llamadas a Last.fm.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.artist_graph_store import GRAPH_WORK_PENDING_SQL
from melora.lastfm.signal_store import LinkGuard
from melora.lastfm.signal_turns import SIGNALS, DueSignal

# Un usuario ya vinculado (el owner) no necesita migración de datos: sus filas se crean aquí.
_ENSURE_SYNC_ROWS = text(
    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at) "
    "SELECT link.user_id, wanted.signal, :now FROM lastfm_link link "
    "CROSS JOIN unnest(CAST(:signals AS text[])) AS wanted(signal) WHERE link.status = 'linked' "
    "ON CONFLICT (user_id, signal) DO NOTHING"
)
# `insufficient_signals`: vinculado pero sin lecturas todavía; el evaluador (S10) lo sustituye.
_ENSURE_READINESS_ROWS = text(
    "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, dimensions, "
    "next_eval_at) SELECT link.user_id, 'insufficient', 'insufficient', 'insufficient_signals', "
    "CAST('{}' AS jsonb), :now FROM lastfm_link link WHERE link.status = 'linked' "
    "ON CONFLICT (user_id) DO NOTHING"
)
_CLAIM_TURN = text(
    "SELECT link.user_id, link.lastfm_username, link.lastfm_username_key FROM lastfm_link link "
    "JOIN personalization_readiness readiness ON readiness.user_id = link.user_id "
    "WHERE link.status = 'linked' AND (EXISTS (SELECT 1 FROM lastfm_signal_sync sync "
    "WHERE sync.user_id = link.user_id AND sync.next_due_at <= :now) OR readiness.next_eval_at <= :now OR "
    + GRAPH_WORK_PENDING_SQL
    + ") "
    "ORDER BY readiness.last_turn_at ASC NULLS FIRST, link.user_id "
    "LIMIT 1 FOR UPDATE OF readiness SKIP LOCKED"
)
_STAMP_TURN = text("UPDATE personalization_readiness SET last_turn_at = :now WHERE user_id = :user_id")
_DUE_SIGNALS = text(
    "SELECT signal, next_due_at, consecutive_failures, page_cursor, current_pass FROM lastfm_signal_sync "
    "WHERE user_id = :user_id AND next_due_at <= :now"
)


@dataclass(frozen=True, slots=True)
class SignalTurn:
    guard: LinkGuard
    #: Nombre tal cual lo guardó el usuario (Last.fm lo muestra con su capitalización).
    username: str


class SignalTurnStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim_turn(self, now: datetime) -> SignalTurn | None:
        """Crea las filas que falten y reclama al `linked` con trabajo vencido servido hace más tiempo."""
        async with self._engine.begin() as connection:
            await connection.execute(_ENSURE_SYNC_ROWS, {"now": now, "signals": list(SIGNALS)})
            await connection.execute(_ENSURE_READINESS_ROWS, {"now": now})
            row = (await connection.execute(_CLAIM_TURN, {"now": now})).mappings().first()
            if row is None:
                return None
            await connection.execute(_STAMP_TURN, {"now": now, "user_id": row["user_id"]})
            return SignalTurn(LinkGuard(row["user_id"], row["lastfm_username_key"]), row["lastfm_username"])

    async def due_signals(self, user_id: UUID, now: datetime) -> list[DueSignal]:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_DUE_SIGNALS, {"user_id": user_id, "now": now})).mappings().all()
        return [
            DueSignal(
                row["signal"], row["next_due_at"], row["consecutive_failures"], row["page_cursor"], row["current_pass"]
            )
            for row in rows
        ]
