"""SQL de la selección de turnos de señales.

El turno se reclama en una transacción corta que fija `last_turn_at`: el usuario pasa al final de la
cola aunque el turno se quede sin ficha, y `SKIP LOCKED` evita que dos workers reclamen a la vez al mismo
usuario. Nada se mantiene abierto durante las llamadas a Last.fm.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.artist_graph_store import GRAPH_WORK_PENDING_SQL
from melora.lastfm.loved_duration_demand import LOVED_AWAITING_DURATION_SQL
from melora.lastfm.signal_store import LinkGuard
from melora.lastfm.signal_turns import SIGNALS, DueSignal

# Un usuario ya vinculado no necesita migración de datos: sus filas se crean aquí.
# `FOR SHARE OF link` (aquí y en la siguiente): la purga de instancia toma `lastfm_link` en EXCLUSIVE; sin este
# bloqueo la lectura podría ver un vínculo anterior a su commit y dejar filas huérfanas después.
_ENSURE_SYNC_ROWS = text(
    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at) "
    "SELECT link.user_id, wanted.signal, :now FROM lastfm_link link "
    "CROSS JOIN unnest(CAST(:signals AS text[])) AS wanted(signal) WHERE link.status = 'linked' "
    "FOR SHARE OF link "
    "ON CONFLICT (user_id, signal) DO NOTHING"
)
# `insufficient_signals`: vinculado pero sin lecturas todavía; el evaluador lo sustituye.
_ENSURE_READINESS_ROWS = text(
    "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, dimensions, "
    "next_eval_at) SELECT link.user_id, 'insufficient', 'insufficient', 'insufficient_signals', "
    "CAST('{}' AS jsonb), :now FROM lastfm_link link WHERE link.status = 'linked' "
    "FOR SHARE OF link ON CONFLICT (user_id) DO NOTHING"
)
# Un usuario con demanda de mixes puede necesitar duraciones aunque no tenga
# señales ni grafo pendientes; lo mismo con un loved que espera duración. `:idle_users` son los que
# el lector ya sabe sin nada que pedir (aplazados en memoria); la exclusión cubre las dos ramas, porque sin ella
# reclamarían turno vacío en cada ciclo.
_DURATION_DEMAND_SQL = (
    " OR ((EXISTS (SELECT 1 FROM mix_generation_state mix WHERE mix.user_id = link.user_id "
    "AND mix.demand <> 'none') "
    "OR EXISTS (SELECT 1 FROM lastfm_loved_item item WHERE item.user_id = link.user_id AND "
    + LOVED_AWAITING_DURATION_SQL
    + ")) AND NOT (link.user_id = ANY(CAST(:idle_users AS uuid[]))))"
)


def _claim_turn_sql(*, duration_demand: bool) -> TextClause:
    return text(
        "SELECT link.user_id, link.lastfm_username, link.lastfm_username_key FROM lastfm_link link "
        "JOIN personalization_readiness readiness ON readiness.user_id = link.user_id "
        "WHERE link.status = 'linked' AND (EXISTS (SELECT 1 FROM lastfm_signal_sync sync "
        "WHERE sync.user_id = link.user_id AND sync.next_due_at <= :now) OR readiness.next_eval_at <= :now OR "
        + GRAPH_WORK_PENDING_SQL
        + (_DURATION_DEMAND_SQL if duration_demand else "")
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
    def __init__(self, engine: AsyncEngine, *, duration_demand: bool = False) -> None:
        self._engine = engine
        self._claim_turn_sql = _claim_turn_sql(duration_demand=duration_demand)
        self._duration_demand = duration_demand

    async def claim_turn(self, now: datetime, *, idle_users: Collection[UUID] = ()) -> SignalTurn | None:
        """Crea las filas que falten y reclama al `linked` con trabajo vencido servido hace más tiempo.

        Con `duration_demand`, tener demanda de mixes también cuenta como trabajo, salvo para `idle_users`.
        """
        # Lote de todos los usuarios: no toma las claves 17 y 16 (no hay un usuario al que atarlas). Crea filas y
        # reclama con `FOR UPDATE SKIP LOCKED`, así que no espera a quien tenga la fila. Aun así el `FOR SHARE` del
        # vínculo y la clave foránea hacia `app_user` pueden cruzarse con el borrado de la cuenta: Postgres lo detecta
        # (`40P01`), y sólo ocurre cuando faltan filas por crear.
        params: dict[str, object] = {"now": now}
        if self._duration_demand:
            params["idle_users"] = list(idle_users)
            params["normalizer_version"] = NORMALIZER_VERSION
        async with self._engine.begin() as connection:
            await connection.execute(_ENSURE_SYNC_ROWS, {"now": now, "signals": list(SIGNALS)})
            await connection.execute(_ENSURE_READINESS_ROWS, {"now": now})
            row = (await connection.execute(self._claim_turn_sql, params)).mappings().first()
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
