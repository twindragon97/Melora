"""SQL de `lastfm_loved_item`: siembra desde la instantánea de loved (M22b S3a, spec m22b-loved-sync DM-2/DM-6/DM-8).

La instantánea son las filas `personalization_signal` con `kind = 'loved'`. El rol `api` solo puede leer de ahí
las columnas de `_SNAPSHOT_COLUMNS` (nunca `SELECT *`) y no puede escribirla. Toda consulta por usuario filtra por `user_id`. `next_batch`, `has_reservable` y
`users_to_sync` son las consultas del planificador, entre usuarios: solo llevan o devuelven `user_id`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind, next_after_transient
from melora.matching.models import ResolutionState
from melora.personalization.ytm_budget_store import ResolutionClass

_LINK_STATUS = text("SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
_ENSURE_SYNC_ROW = text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:user_id) ON CONFLICT DO NOTHING")

# Mientras el usuario no haya completado la carga inicial, todo lo que siembra es `loved_bulk`; después,
# lo nuevo es `loved_incremental` (DM-6). La clase se calcula de la fila de sync, en la misma transacción.
_SEED_ITEMS = text(
    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, loved_at, "
    "normalizer_version, resolution_class, resolution_state) "
    "SELECT signal.user_id, signal.artist_key, signal.title_key, signal.artist_name, signal.title, "
    "signal.event_at, signal.normalizer_version, "
    "CASE WHEN EXISTS (SELECT 1 FROM lastfm_loved_sync sync WHERE sync.user_id = :user_id "
    "AND sync.initial_completed_at IS NULL) THEN :bulk_class ELSE :incremental_class END, "
    "'pending_resolution' "
    "FROM personalization_signal signal WHERE signal.user_id = :user_id AND signal.kind = 'loved' "
    "ON CONFLICT (user_id, artist_key, title_key) DO NOTHING"
)
# DM-8 paso 4: borra lo que ya no está en la instantánea y nunca aplicó un like. Un ítem con `like_outcome`
# puesto no se toca jamás (es biblioteca del usuario). Un `resolved` sin `like_outcome` es un estado intermedio: si la
# clave desaparece antes de que actúe el escritor del like (S5 aborta con ABORTED_SIGNAL_GONE), se limpia aquí.
# `match_resolution` no tiene `user_id`: se une por el `resolution_id` del propio ítem y se defiende igualmente con
# `requested_by_user_id` (A22/A24): un expediente que no es del usuario cuenta como cerrado, igual que en
# `_CLOSE_ABANDONED_PICKS`. Un caso borrado (`resolution_id IS NULL`, por ON DELETE SET NULL) también (hallazgo R3).
_REMOVE_UNLOVED_WITHOUT_LIKE = text(
    "DELETE FROM lastfm_loved_item item WHERE item.user_id = :user_id "
    "AND NOT EXISTS (SELECT 1 FROM personalization_signal signal WHERE signal.user_id = :user_id "
    "AND signal.kind = 'loved' AND signal.artist_key = item.artist_key AND signal.title_key = item.title_key) "
    "AND (item.resolution_state IN ('pending_resolution', 'no_match', 'failed') "
    "OR (item.resolution_state = 'needs_pick' AND (item.resolution_id IS NULL "
    "OR NOT EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id "
    "AND resolution.requested_by_user_id = :user_id) "
    "OR EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id "
    "AND resolution.requested_by_user_id = :user_id "
    "AND resolution.state IN (:dismissed_state, :expired_state)))) "
    "OR (item.resolution_state = 'resolved' AND item.like_outcome IS NULL))"
)
# DM-8 paso 5: tras una lectura completa posterior a su último cambio, un `failed` vuelve a intentarse.
_RETRY_FAILED_AFTER_FULL_READ = text(
    "UPDATE lastfm_loved_item item SET resolution_state = 'pending_resolution', transient_failures = 0, "
    "not_before = NULL, updated_at = now() "
    "WHERE item.user_id = :user_id AND item.resolution_state = 'failed' "
    "AND EXISTS (SELECT 1 FROM lastfm_signal_sync full_read WHERE full_read.user_id = :user_id "
    "AND full_read.signal = 'loved_full' AND full_read.last_success_at > item.updated_at "
    "AND full_read.last_outcome IN (:ok_outcome, :empty_outcome))"
)
# DM-10 / R14: la importación inicial se da por completada una sola vez, cuando (ii) hubo una lectura completa que
# sembró algo (`ok`, `empty` o `malformed`, terminada antes de `:seeded_before`), (iii) no queda ningún ítem
# `pending_resolution` y (iv) ninguna loved del usuario carece de ítem. Los demás estados no bloquean.
# La (ii) NO demuestra que las páginas estén sembradas: `last_success_at` es reloj del worker y anterior a su commit.
# Lo que cierra R14 es la (iv), junto con la (iii). Un `malformed` también cuenta (R55, R80): sin ello, un `malformed`
# persistente dejaría la importación en `importing` para siempre. Con uno transitorio la marca puede llegar antes de que
# el siguiente barrido completo (que se reprograma pronto) siembre lo que faltaba, y entonces vuelve a haber pendientes.
# S9: un `loved_full` con `malformed` persistente no puede mostrar «al día».
_MARK_INITIAL_COMPLETED = text(
    "UPDATE lastfm_loved_sync SET initial_completed_at = now(), updated_at = now() "
    "WHERE user_id = :user_id AND initial_completed_at IS NULL "
    "AND EXISTS (SELECT 1 FROM lastfm_signal_sync full_read WHERE full_read.user_id = :user_id "
    "AND full_read.signal = 'loved_full' AND full_read.last_success_at <= :seeded_before "
    "AND full_read.last_outcome IN (:ok_outcome, :empty_outcome, :malformed_outcome)) "
    "AND NOT EXISTS (SELECT 1 FROM lastfm_loved_item pending WHERE pending.user_id = :user_id "
    "AND pending.resolution_state = 'pending_resolution') "
    "AND NOT EXISTS (SELECT 1 FROM personalization_signal signal WHERE signal.user_id = :user_id "
    "AND signal.kind = 'loved' AND NOT EXISTS (SELECT 1 FROM lastfm_loved_item seeded "
    "WHERE seeded.user_id = :user_id AND seeded.artist_key = signal.artist_key "
    "AND seeded.title_key = signal.title_key))"
)
# Elegir en «Needs your pick» cierra el expediente con `track_id`; aquí el ítem lo recoge y queda `resolved` para que el
# escritor del like actúe en el siguiente turno. `resolution_id` se conserva como procedencia. El filtro por
# `requested_by_user_id` es defensa de aislamiento: `match_resolution` no tiene otro dueño.
_SETTLE_RESOLVED_PICKS = text(
    "UPDATE lastfm_loved_item item SET resolution_state = 'resolved', track_id = resolution.track_id, "
    "updated_at = now() FROM match_resolution resolution "
    "WHERE item.user_id = :user_id AND item.resolution_state = 'needs_pick' "
    "AND resolution.id = item.resolution_id AND resolution.track_id IS NOT NULL "
    "AND resolution.state IN (:resolved_manual_state, :resolved_auto_state) "
    "AND resolution.requested_by_user_id = :user_id"
)
# D-316 Q4: un pick pasa a «Couldn't be added» si no tiene expediente, si su expediente no es del usuario (A22: nunca
# se enlazará ni se liquidará) o si el suyo está descartado/caducado, lleve pista o no (R48: un descartado con pista
# no es una elección y `settle` ya no lo recoge). Un expediente abierto (`needs_choice`) no entra.
_CLOSE_ABANDONED_PICKS = text(
    "UPDATE lastfm_loved_item item SET resolution_state = 'no_match', updated_at = now() "
    "WHERE item.user_id = :user_id AND item.resolution_state = 'needs_pick' "
    "AND (item.resolution_id IS NULL "
    "OR NOT EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id "
    "AND resolution.requested_by_user_id = :user_id) "
    "OR EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id "
    "AND resolution.requested_by_user_id = :user_id "
    "AND resolution.state IN (:dismissed_state, :expired_state)))"
)
# DM-7: la biblioteca manda sobre Last.fm. Un ítem con like aplicado cuya fila de `track_like` ya no existe se marca
# `removed_locally_at` (el usuario quitó el like aquí), y se desmarca si la fila vuelve. No mira señales: un re-love en
# Last.fm no lo limpia. No toca `updated_at`: solo lo compara el reintento de `failed`, y un ítem con `like_outcome`
# nunca está `failed`. Se compara con `item.track_id` (la pista sobre la que se dio el like): no hay código que mueva
# likes al fusionar pistas.
_MARK_REMOVED_LOCALLY = text(
    "UPDATE lastfm_loved_item item SET removed_locally_at = now() "
    "WHERE item.user_id = :user_id AND item.like_outcome IS NOT NULL AND item.removed_locally_at IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM track_like liked WHERE liked.user_id = :user_id AND liked.track_id = item.track_id)"
)
_UNMARK_REMOVED_LOCALLY = text(
    "UPDATE lastfm_loved_item item SET removed_locally_at = NULL "
    "WHERE item.user_id = :user_id AND item.removed_locally_at IS NOT NULL "
    "AND EXISTS (SELECT 1 FROM track_like liked WHERE liked.user_id = :user_id AND liked.track_id = item.track_id)"
)
# `signal_store` fija `last_success_at` también en un barrido `malformed`; solo `ok` y `empty` son lectura completa buena.
_FULL_READ_OK_OUTCOME = "ok"
_FULL_READ_EMPTY_OUTCOME = "empty"
# Solo lo acepta `mark_initial_completed` (R55); el reintento de `failed` sigue sin contarlo como lectura buena.
_FULL_READ_MALFORMED_OUTCOME = "malformed"
# Quien vació todos sus loved no tiene filas de señal (M23a las borra), pero sí fila de sync hasta la purga: sin
# la unión, el runner no limpiaría sus ítems y el resolvedor daría like a algo que acaba de desmarcar (hallazgo R10).
_USERS_TO_SYNC = text(
    "SELECT user_id FROM personalization_signal WHERE kind = 'loved' UNION SELECT user_id FROM lastfm_loved_sync"
)

# Elegible: pendiente y sin espera vigente. Lo comparten la selección y `has_reservable` para no divergir.
_ELIGIBLE = "item.resolution_state = 'pending_resolution' AND (item.not_before IS NULL OR item.not_before <= now())"
# DM-8 paso 6 (selección). Es la única consulta entre usuarios por diseño (es el planificador): cada fila lleva
# su `user_id` para que las escrituras posteriores filtren por él. No bloquea filas: el runner tiene el advisory lock.
# Primero todas las incrementales, luego las bulk; dentro de una clase, una por usuario y ronda (ROW_NUMBER), y en
# cada ronda va antes quien lleva más tiempo sin resolver (`last_resolution_at` NULLS FIRST).
_NEXT_BATCH = text(
    "SELECT ranked.user_id, ranked.artist_key, ranked.title_key, ranked.artist_name, ranked.title, "
    "ranked.loved_at, ranked.normalizer_version, ranked.resolution_class, ranked.awaiting_duration_since "
    "FROM (SELECT item.user_id, item.artist_key, item.title_key, item.artist_name, item.title, item.loved_at, "
    "item.normalizer_version, item.resolution_class, item.awaiting_duration_since, "
    "ROW_NUMBER() OVER (PARTITION BY item.user_id, item.resolution_class "
    "ORDER BY item.first_seen_at, item.artist_key, item.title_key) AS round_number "
    f"FROM lastfm_loved_item item WHERE {_ELIGIBLE}) ranked "
    "LEFT JOIN lastfm_loved_sync sync ON sync.user_id = ranked.user_id "
    "ORDER BY CASE WHEN ranked.resolution_class = :incremental_class THEN 0 ELSE 1 END, ranked.round_number, "
    "sync.last_resolution_at NULLS FIRST, ranked.user_id, ranked.artist_key, ranked.title_key "
    "LIMIT :limit"
)
_HAS_RESERVABLE = text(
    f"SELECT EXISTS (SELECT 1 FROM lastfm_loved_item item WHERE item.resolution_class = :resolution_class "
    f"AND {_ELIGIBLE})"
)

# S4b2: transiciones del ítem (spec m22b-s4-resolution §5). Toda escritura recomprueba el estado y filtra por el
# `user_id` del propio ítem: si otro turno ya lo sacó de `pending_resolution`, no se pisa.
_OWN_PENDING_ITEM = (
    "WHERE user_id = :user_id AND artist_key = :artist_key AND title_key = :title_key "
    "AND resolution_state = 'pending_resolution'"
)
# Al salir de `pending_resolution` se limpian el contador y la espera (spec §3.1).
_LEAVE_PENDING = "transient_failures = 0, not_before = NULL, updated_at = now(), awaiting_duration_since = NULL"
_SETTLE_RESOLVED = text(
    "UPDATE lastfm_loved_item SET resolution_state = 'resolved', track_id = :track_id, "
    f"resolution_id = :resolution_id, {_LEAVE_PENDING} {_OWN_PENDING_ITEM}"
)
_SETTLE_NEEDS_PICK = text(
    "UPDATE lastfm_loved_item SET resolution_state = 'needs_pick', resolution_id = :resolution_id, "
    f"{_LEAVE_PENDING} {_OWN_PENDING_ITEM}"
)
_SETTLE_NO_MATCH = text(
    f"UPDATE lastfm_loved_item SET resolution_state = 'no_match', {_LEAVE_PENDING} {_OWN_PENDING_ITEM}"
)
# Bloquea la fila para leer el contador: dos `settle` del mismo ítem no pueden contar el mismo fallo dos veces.
_LOCK_TRANSIENT_FAILURES = text(
    f"SELECT transient_failures FROM lastfm_loved_item {_OWN_PENDING_ITEM} FOR UPDATE"
)
# `failed` fija `updated_at`: el reintento semanal compara `last_success_at > item.updated_at`.
_SETTLE_FAILED = text(
    f"UPDATE lastfm_loved_item SET resolution_state = 'failed', {_LEAVE_PENDING} {_OWN_PENDING_ITEM}"
)
_SETTLE_TRANSIENT_RETRY = text(
    "UPDATE lastfm_loved_item SET transient_failures = :transient_failures, not_before = :not_before, "
    f"updated_at = now() {_OWN_PENDING_ITEM}"
)
_NO_WRITE_KINDS = frozenset({LovedOutcomeKind.RATE_LIMITED, LovedOutcomeKind.NO_BUDGET, LovedOutcomeKind.SPACING})
_SETTLE_WAIT_UNTIL = text(
    f"UPDATE lastfm_loved_item SET not_before = :not_before, updated_at = now() {_OWN_PENDING_ITEM}"
)
# Espera de duración (D-317): el inicio se fija una vez; COALESCE conserva el de la primera espera.
_SETTLE_WAIT_FOR_DURATION = text(
    "UPDATE lastfm_loved_item SET not_before = :not_before, "
    f"awaiting_duration_since = COALESCE(awaiting_duration_since, now()), updated_at = now() {_OWN_PENDING_ITEM}"
)
_MARK_RESOLUTION_ATTEMPT = text(
    "UPDATE lastfm_loved_sync SET last_resolution_at = now(), updated_at = now() WHERE user_id = :user_id"
)
# S7-a: ítems que el escritor del like aún no ha tratado. Orden estable: más antiguos primero, los sin fecha al final.
_RESOLVED_WITHOUT_LIKE = text(
    "SELECT item.artist_key, item.title_key FROM lastfm_loved_item item "
    "WHERE item.user_id = :user_id AND item.resolution_state = 'resolved' AND item.like_outcome IS NULL "
    "ORDER BY item.loved_at NULLS LAST, item.artist_key, item.title_key"
)
# D-319: qué ítems del usuario cuelgan de un expediente. Solo lectura; filtra por `user_id` (un expediente ajeno
# devuelve vacío).
_KEYS_FOR_RESOLUTION = text(
    "SELECT item.artist_key, item.title_key FROM lastfm_loved_item item "
    "WHERE item.user_id = :user_id AND item.resolution_id = :resolution_id "
    "ORDER BY item.artist_key, item.title_key"
)


@dataclass(frozen=True)
class LovedItem:
    user_id: UUID
    artist_key: str
    title_key: str
    artist_name: str
    title: str
    loved_at: datetime | None
    normalizer_version: int
    resolution_class: ResolutionClass
    # Desde cuándo espera a que se conozca su duración (D-317); el orquestador aplica el límite de 24 h.
    awaiting_duration_since: datetime | None = None


class LovedItemStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def seed_user(self, user_id: UUID) -> int:
        """Crea las filas que falten para las loved del usuario; devuelve cuántas insertó.

        Bloquea el vínculo antes de escribir (orden vínculo -> resto, como `signal_purge`): sin él, una
        siembra concurrente a la desvinculación recrearía `lastfm_loved_sync` y la dejaría huérfana.
        """
        async with self._engine.begin() as connection:
            link = (await connection.execute(_LINK_STATUS, {"user_id": user_id})).first()
            if link is None or link[0] != "linked":
                return 0
            await connection.execute(_ENSURE_SYNC_ROW, {"user_id": user_id})
            result = await connection.execute(
                _SEED_ITEMS,
                {
                    "user_id": user_id,
                    "bulk_class": ResolutionClass.LOVED_BULK.value,
                    "incremental_class": ResolutionClass.LOVED_INCREMENTAL.value,
                },
            )
            return result.rowcount

    async def remove_unloved_without_like(self, user_id: UUID) -> int:
        """Borra los ítems que dejaron de estar en loved sin haber aplicado like; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _REMOVE_UNLOVED_WITHOUT_LIKE,
                {
                    "user_id": user_id,
                    "dismissed_state": ResolutionState.DISMISSED.value,
                    "expired_state": ResolutionState.EXPIRED.value,
                },
            )
            return result.rowcount

    async def settle_resolved_picks(self, user_id: UUID) -> int:
        """Pasa a `resolved` los `needs_pick` cuyo expediente ya se cerró con pista; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _SETTLE_RESOLVED_PICKS,
                {
                    "user_id": user_id,
                    "resolved_manual_state": ResolutionState.RESOLVED_MANUAL.value,
                    "resolved_auto_state": ResolutionState.RESOLVED_AUTO.value,
                },
            )
            return result.rowcount

    async def close_abandoned_picks(self, user_id: UUID) -> int:
        """Pasa a `no_match` los `needs_pick` sin expediente o con uno descartado/caducado; devuelve cuántos."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _CLOSE_ABANDONED_PICKS,
                {
                    "user_id": user_id,
                    "dismissed_state": ResolutionState.DISMISSED.value,
                    "expired_state": ResolutionState.EXPIRED.value,
                },
            )
            return result.rowcount

    async def retry_failed_after_full_read(self, user_id: UUID) -> int:
        """Devuelve a `pending_resolution` los `failed` anteriores a la última lectura completa."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _RETRY_FAILED_AFTER_FULL_READ,
                {
                    "user_id": user_id,
                    "ok_outcome": _FULL_READ_OK_OUTCOME,
                    "empty_outcome": _FULL_READ_EMPTY_OUTCOME,
                },
            )
            return result.rowcount

    async def mark_initial_completed(self, user_id: UUID, seeded_before: datetime) -> bool:
        """Marca la importación inicial como completada si se cumplen las cuatro condiciones; devuelve si marcó."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _MARK_INITIAL_COMPLETED,
                {
                    "user_id": user_id,
                    "seeded_before": seeded_before,
                    "ok_outcome": _FULL_READ_OK_OUTCOME,
                    "empty_outcome": _FULL_READ_EMPTY_OUTCOME,
                    "malformed_outcome": _FULL_READ_MALFORMED_OUTCOME,
                },
            )
            return result.rowcount == 1

    async def reconcile_removed_locally(self, user_id: UUID) -> tuple[int, int]:
        """DM-7: devuelve (marcados, desmarcados) `removed_locally_at`, en una transacción."""
        async with self._engine.begin() as connection:
            marked = await connection.execute(_MARK_REMOVED_LOCALLY, {"user_id": user_id})
            unmarked = await connection.execute(_UNMARK_REMOVED_LOCALLY, {"user_id": user_id})
            return marked.rowcount, unmarked.rowcount

    async def settle(self, item: LovedItem, outcome: LovedOutcome, *, now: datetime, jitter: float) -> bool:
        """Aplica la salida del resolvedor al ítem en una transacción; devuelve si la fila se actualizó.

        Las salidas que no cuentan intento (RATE_LIMITED, NO_BUDGET, SPACING, WAIT sin fecha) no escriben nada.
        `now` y `jitter` solo sirven al cálculo del backoff; los sellos `updated_at` son `now()` de la base.
        """
        kind = outcome.kind
        if kind in _NO_WRITE_KINDS or (kind is LovedOutcomeKind.WAIT and outcome.until is None):
            return False
        key = {"user_id": item.user_id, "artist_key": item.artist_key, "title_key": item.title_key}
        async with self._engine.begin() as connection:
            if kind is LovedOutcomeKind.WAIT:
                statement = _SETTLE_WAIT_FOR_DURATION if outcome.awaiting_duration else _SETTLE_WAIT_UNTIL
                result = await connection.execute(statement, {**key, "not_before": outcome.until})
                return result.rowcount > 0
            if kind is LovedOutcomeKind.RESOLVED:
                resolution_id = outcome.resolution_id if outcome.own_case else None
                statement, params = _SETTLE_RESOLVED, {
                    **key,
                    "track_id": outcome.track_id,
                    "resolution_id": resolution_id,
                }
            elif kind is LovedOutcomeKind.NEEDS_PICK:
                statement, params = _SETTLE_NEEDS_PICK, {**key, "resolution_id": outcome.resolution_id}
            elif kind is LovedOutcomeKind.NO_MATCH:
                statement, params = _SETTLE_NO_MATCH, key
            else:
                current = (await connection.execute(_LOCK_TRANSIENT_FAILURES, key)).scalar()
                if current is None:
                    return False
                step = next_after_transient(current, now=now, jitter=jitter)
                if step.failed:
                    statement, params = _SETTLE_FAILED, key
                else:
                    statement = _SETTLE_TRANSIENT_RETRY
                    params = {**key, "transient_failures": step.transient_failures, "not_before": step.not_before}
            result = await connection.execute(statement, params)
            if result.rowcount == 0:
                return False
            await connection.execute(_MARK_RESOLUTION_ATTEMPT, {"user_id": item.user_id})
            return True

    async def resolved_without_like(self, user_id: UUID) -> list[tuple[str, str]]:
        """Claves `(artist_key, title_key)` de los ítems del usuario resueltos a los que aún no se aplicó like."""
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_RESOLVED_WITHOUT_LIKE, {"user_id": user_id})).all()
        return [(row[0], row[1]) for row in rows]

    async def keys_for_resolution(self, user_id: UUID, resolution_id: UUID) -> list[tuple[str, str]]:
        """Claves `(artist_key, title_key)` de los ítems del usuario ligados a ese expediente."""
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(_KEYS_FOR_RESOLUTION, {"user_id": user_id, "resolution_id": resolution_id})
            ).all()
        return [(row[0], row[1]) for row in rows]

    async def users_to_sync(self) -> list[UUID]:
        """Usuarios con instantánea de loved o con fila de sync (incluye a quien ya desmarcó todo)."""
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_USERS_TO_SYNC)).all()
        return [row[0] for row in rows]

    async def next_batch(self, limit: int) -> list[LovedItem]:
        """Hasta `limit` ítems elegibles: incrementales antes que bulk, y un ítem por usuario y ronda."""
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    _NEXT_BATCH, {"limit": limit, "incremental_class": ResolutionClass.LOVED_INCREMENTAL.value}
                )
            ).all()
        return [
            LovedItem(
                user_id=row[0],
                artist_key=row[1],
                title_key=row[2],
                artist_name=row[3],
                title=row[4],
                loved_at=row[5],
                normalizer_version=row[6],
                resolution_class=ResolutionClass(row[7]),
                awaiting_duration_since=row[8],
            )
            for row in rows
        ]

    async def has_reservable(self, klass: ResolutionClass) -> bool:
        """Si hay algún ítem elegible de esa clase (solo entonces el runner renueva la demanda)."""
        async with self._engine.connect() as connection:
            result = await connection.execute(_HAS_RESERVABLE, {"resolution_class": klass.value})
            return bool(result.scalar())
