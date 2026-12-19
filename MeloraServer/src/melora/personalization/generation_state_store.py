"""SQL del estado de generación por usuario.

`mix_generation_state` guarda, por usuario, la demanda pendiente, el plazo del siguiente turno y el resultado del
último. Este almacén sólo elige a quién le toca y anota cómo terminó el turno; qué se hace en el turno es del
generador. Sin registros: nada de aquí debe salir a un log.

Orden de turno: primero quien aún no tiene ningún mix, y a igualdad quien lleva más tiempo sin turno (`NULL`
antes que cualquier fecha). No se usa un criterio intermedio de «sesión usada en los últimos 30 días»:
el worker no tiene permiso sobre `session` y leer `listen` contradiría el interruptor de historial.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.data.advisory_lock import acquire_personalization_instance_gate, acquire_personalization_user_lock
from melora.personalization.radio_on_demand import RADIO_ON_DEMAND_TARGET
from melora.platform.errors import PersonalizationLockTimeoutError

logger = logging.getLogger(__name__)

#: Separación entre turnos de un mismo usuario; también el arrendamiento que deja `claim_next`.
MIX_TURN_INTERVAL = timedelta(minutes=5)
#: El primer turno de quien cruza a `ready` se reparte al azar en esta ventana para no hacer una ráfaga.
INITIAL_GENERATION_JITTER = timedelta(minutes=30)
#: Tanda máxima de `promote_due_regenerations`.
REGENERATION_PROMOTION_BATCH = 50

DEMAND_NONE = "none"
DEMAND_INITIAL = "initial"
DEMAND_FILLING = "filling"
DEMAND_REGENERATION = "regeneration"

# Una radio `on_demand` que se llena y aún no tiene pistas. Pone al usuario el primero (es la que el
# usuario espera ver) en el orden de `claim_next`.
_UNBUILT_RADIO_SQL = (
    "EXISTS (SELECT 1 FROM mix r WHERE r.user_id = s.user_id AND r.origin = 'on_demand' AND r.is_filling "
    "AND NOT EXISTS (SELECT 1 FROM mix_item i WHERE i.mix_id = r.id AND i.generation = r.current_generation))"
)

# `FOR UPDATE ... SKIP LOCKED` evita que dos workers elijan a la vez al mismo usuario. Al soltarse el cerrojo en el
# commit, el `UPDATE not_before` es lo que impide que otro lo reclame de inmediato.
#
# Una radio parcial (1 a 49 pistas, `is_filling`) también es elegible con demanda `none`, pero sin prioridad: va tras
# las sin construir. El objetivo (`RADIO_ON_DEMAND_TARGET`, el de `target_items`) es parámetro. `record_turn` escribe la demanda sin
# comprobar y puede pisar la de `radio_request`; por eso la elegibilidad no depende de ella. Una cerrada sin grafo o llena tiene
# `is_filling = false` y no cuenta.
_PARTIAL_RADIO_SQL = (
    "EXISTS (SELECT 1 FROM mix r WHERE r.user_id = s.user_id AND r.origin = 'on_demand' AND r.is_filling "
    "AND (SELECT count(*) FROM mix_item i WHERE i.mix_id = r.id AND i.generation = r.current_generation) "
    "< CAST(:radio_target AS integer))"
)
_CLAIM_NEXT = text(
    "WITH candidate AS ("
    " SELECT s.user_id, l.lastfm_username_key FROM mix_generation_state s"
    " LEFT JOIN lastfm_link l ON l.user_id = s.user_id AND l.status = 'linked'"
    " WHERE (s.demand <> 'none' OR " + _PARTIAL_RADIO_SQL + ") AND s.not_before <= now()"
    " ORDER BY NOT " + _UNBUILT_RADIO_SQL + ","
    " EXISTS (SELECT 1 FROM mix m WHERE m.user_id = s.user_id), s.last_turn_at ASC NULLS FIRST"
    " LIMIT 1 FOR UPDATE OF s SKIP LOCKED) "
    "UPDATE mix_generation_state s SET not_before = now() + make_interval(secs => CAST(:lease_seconds AS double precision)) "
    "FROM candidate c WHERE s.user_id = c.user_id RETURNING c.user_id, c.lastfm_username_key, s.purge_epoch"
)
_READ_STATE = text(
    "SELECT demand, cycle_turns, needs_tag_fill FROM mix_generation_state WHERE user_id = :user_id"
)
_HAS_FILLING_RADIO = text(
    "SELECT EXISTS (SELECT 1 FROM mix WHERE user_id = :user_id AND origin = 'on_demand' AND is_filling)"
)
_REQUEST_INITIAL = text(
    "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:user_id, 'initial', "
    "now() + random() * make_interval(secs => CAST(:jitter_seconds AS double precision))) "
    "ON CONFLICT (user_id) DO UPDATE SET demand = 'initial', not_before = EXCLUDED.not_before "
    "WHERE mix_generation_state.demand = 'none'"
)
# Barrido de arranque: quien ya era `ready` antes de que existiera esta tabla (o cuyo cruce no dejó fila) no tiene
# demanda. Mismo reparto al azar que `_REQUEST_INITIAL`; `random()` se evalúa por fila. No exige vínculo de Last.fm.
_BOOTSTRAP_MISSING = text(
    "INSERT INTO mix_generation_state (user_id, demand, not_before) "
    "SELECT r.user_id, 'initial', now() + random() * make_interval(secs => CAST(:jitter_seconds AS double precision)) "
    "FROM personalization_readiness r "
    "WHERE r.engine_state = 'ready' "
    "ON CONFLICT (user_id) DO NOTHING"
)
_RECORD_TURN = text(
    "UPDATE mix_generation_state SET last_turn_at = now(), last_outcome = :outcome, "
    "cycle_turns = CASE WHEN :demand_after = 'none' OR :reset_cycle THEN 0 "
    "WHEN :counts_toward_cycle THEN cycle_turns + 1 ELSE cycle_turns END, "
    "not_before = :next_not_before, demand = :demand_after, needs_tag_fill = :needs_tag_fill "
    "WHERE user_id = :user_id AND purge_epoch = :epoch"
)
# La época con la que se reclamó el turno sigue vigente: una purga la incrementa, y entonces todo lo que el turno
# lleve a medias se descarta.
_EPOCH_HOLDS = text("SELECT 1 FROM mix_generation_state WHERE user_id = :user_id AND purge_epoch = :epoch")
_PROMOTE_DUE = text(
    "UPDATE mix_generation_state SET demand = 'regeneration', not_before = now() WHERE user_id IN ("
    " SELECT s.user_id FROM mix_generation_state s WHERE s.demand = 'none'"
    " AND EXISTS (SELECT 1 FROM mix m WHERE m.user_id = s.user_id AND m.origin = 'system' AND m.next_due_at <= now())"
    " ORDER BY s.user_id LIMIT :batch FOR UPDATE OF s SKIP LOCKED)"
)


@dataclass(frozen=True, slots=True)
class TurnGuard:
    """El usuario y la época de purga con las que se reclamó el turno de generación."""

    user_id: uuid.UUID
    purge_epoch: int


@dataclass(frozen=True, slots=True)
class ClaimedTurn:
    """A quién le toca: lo justo para construir la `TurnGuard` del turno."""

    user_id: uuid.UUID
    #: `None` si el usuario no tiene Last.fm vinculado.
    username_key: str | None
    purge_epoch: int

    @property
    def guard(self) -> TurnGuard:
        return TurnGuard(self.user_id, self.purge_epoch)


async def hold_turn_guard(connection: AsyncConnection, guard: TurnGuard) -> bool:
    """Toma las claves de personalización y comprueba la época; debe ser lo primero que hace la transacción.

    `False` si la fila de estado ya no existe o su época cambió: el turno es de antes de una purga y no escribe.
    Si una clave vence, `PersonalizationLockTimeoutError` (ver `when_account_gone`).
    """
    await acquire_personalization_instance_gate(connection, exclusive=False)
    await acquire_personalization_user_lock(connection, guard.user_id)
    row = await connection.execute(_EPOCH_HOLDS, {"user_id": guard.user_id, "epoch": guard.purge_epoch})
    return row.first() is not None


@dataclass(frozen=True, slots=True)
class GenerationState:
    """Lo que `claim_next` no devuelve y el turno necesita: la demanda y el ciclo en curso."""

    demand: str
    cycle_turns: int
    needs_tag_fill: bool


async def request_initial_on(
    connection: AsyncConnection, user_id: uuid.UUID, jitter: timedelta = INITIAL_GENERATION_JITTER
) -> None:
    """`request_initial` dentro de la transacción de quien llama (el evaluador, al cruzar a `ready`)."""
    await connection.execute(_REQUEST_INITIAL, {"user_id": user_id, "jitter_seconds": jitter.total_seconds()})


class PostgresGenerationStateStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim_next(self) -> ClaimedTurn | None:
        """Elige al siguiente usuario y lo aparta `MIX_TURN_INTERVAL`; `None` si nadie está listo."""
        async with self._engine.begin() as connection:
            row = (
                await connection.execute(
                    _CLAIM_NEXT,
                    {"lease_seconds": MIX_TURN_INTERVAL.total_seconds(), "radio_target": RADIO_ON_DEMAND_TARGET},
                )
            ).first()
        if row is None:
            return None
        return ClaimedTurn(user_id=row.user_id, username_key=row.lastfm_username_key, purge_epoch=row.purge_epoch)

    async def read_state(self, user_id: uuid.UUID) -> GenerationState:
        """Demanda, turnos del ciclo y relleno pedido; sin fila, el estado vacío (`none`)."""
        async with self._engine.connect() as connection:
            row = (await connection.execute(_READ_STATE, {"user_id": user_id})).first()
        if row is None:
            return GenerationState(DEMAND_NONE, 0, False)
        return GenerationState(row.demand, row.cycle_turns, row.needs_tag_fill)

    async def has_filling_radio(self, user_id: uuid.UUID) -> bool:
        """Si el usuario tiene una radio `on_demand` llenándose; el lector de señales lo pregunta antes de cargar nada."""
        async with self._engine.connect() as connection:
            return bool((await connection.execute(_HAS_FILLING_RADIO, {"user_id": user_id})).scalar())

    async def request_initial(self, user_id: uuid.UUID, jitter: timedelta = INITIAL_GENERATION_JITTER) -> None:
        """Cruce a `ready`: pide la generación inicial si no había demanda; no pisa una demanda en curso."""
        async with self._engine.begin() as connection:
            await request_initial_on(connection, user_id, jitter)

    async def bootstrap_missing_states(self, jitter: timedelta = INITIAL_GENERATION_JITTER) -> int:
        """Pide la generación inicial de quien está `ready` y aún no tiene fila; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_BOOTSTRAP_MISSING, {"jitter_seconds": jitter.total_seconds()})
        return result.rowcount

    async def record_turn(
        self,
        guard: TurnGuard,
        outcome: str,
        *,
        counts_toward_cycle: bool,
        next_not_before: datetime | None,
        demand_after: str,
        needs_tag_fill: bool,
        reset_cycle: bool = False,
    ) -> None:
        """Anota el fin de un turno (`awaiting_duration` no cuenta para el ciclo).

        Demanda `none` reinicia el ciclo; `reset_cycle` lo reinicia con la demanda viva (el reintento tras
        `MIX_RETRY_AFTER` empieza un ciclo nuevo, con sus seis turnos de relleno). Si la época cambió (una purga
        a mitad del turno) no escribe nada; si una clave vence, tampoco: el arrendamiento del reclamo reintenta.
        """
        try:
            async with self._engine.begin() as connection:
                await acquire_personalization_instance_gate(connection, exclusive=False)
                await acquire_personalization_user_lock(connection, guard.user_id)
                await connection.execute(
                    _RECORD_TURN,
                    {
                        "user_id": guard.user_id,
                        "epoch": guard.purge_epoch,
                        "outcome": outcome,
                        "counts_toward_cycle": counts_toward_cycle,
                        "next_not_before": next_not_before,
                        "demand_after": demand_after,
                        "needs_tag_fill": needs_tag_fill,
                        "reset_cycle": reset_cycle,
                    },
                )
        except PersonalizationLockTimeoutError:
            logger.warning("generation turn not recorded, lock timeout user=%s", guard.user_id)

    async def promote_due_regenerations(self) -> int:
        """Pasa a `regeneration` a quien no tiene demanda y tiene un mix vencido; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_PROMOTE_DUE, {"batch": REGENERATION_PROMOTION_BATCH})
        return result.rowcount
