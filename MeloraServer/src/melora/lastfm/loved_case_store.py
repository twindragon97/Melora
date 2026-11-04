"""Abrir (o reutilizar) el expediente `match_resolution` de una loved y apuntar el ítem a él (M22b S4c).

Módulo aparte y no un método de `LovedItemStore`: toca `match_resolution`, que no es de ese almacén, y su
contrato (una sola transacción que toca dos tablas) se prueba mejor aislado. Spec: m22b-s4-resolution §1.2.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.lastfm.loved_free_stages import FreeHit, loved_source_reference
from melora.lastfm.loved_item_store import LovedItem
from melora.matching.models import RequestKind, ResolutionState
from melora.matching.store import adopt_resolved_mapping

# Lo que devuelve `adopt_resolved_mapping` cuando el expediente ya no estaba abierto.
_CASE_NOT_OPEN = -1

# Estados de `match_resolution` que aún pueden cambiar (el índice único parcial de 0042).
_OPEN_RESOLUTION_STATES = "'queued', 'needs_choice', 'transient_failure'"

_NEEDS_CHOICE_STATE = "needs_choice"

_OWN_OPEN_CASE = text(
    "SELECT id, state FROM match_resolution "
    "WHERE requested_by_user_id = :user_id AND source_reference = :source_reference "
    f"AND track_id IS NULL AND state IN ({_OPEN_RESOLUTION_STATES})"
)

_OWN_CLOSED_CASE_PICK = text(
    "SELECT track_id FROM match_resolution "
    "WHERE id = :id AND requested_by_user_id = :user_id "
    "AND state IN (:resolved_manual, :resolved_auto) AND track_id IS NOT NULL"
)

_LOCK_OWN_OPEN_CASE = text(
    "SELECT state FROM match_resolution "
    "WHERE id = :id AND requested_by_user_id = :user_id "
    f"AND track_id IS NULL AND state IN ({_OPEN_RESOLUTION_STATES}) FOR UPDATE"
)

_EXPIRE_OWN_CASE = text(
    "UPDATE match_resolution SET state = 'expired', failure_kind = NULL, updated_at = now() "
    "WHERE id = :id AND requested_by_user_id = :user_id "
    f"AND track_id IS NULL AND state IN ({_OPEN_RESOLUTION_STATES})"
)

# `ON CONFLICT DO NOTHING` sin objetivo: el conflicto posible es el del índice único parcial
# `uq_match_resolution_open_per_source`, que no se puede nombrar como objetivo de un índice parcial sin repetir su predicado.
_INSERT_LOVED_CASE = text(
    "INSERT INTO match_resolution "
    "(id, target_title, target_artists, target_album, target_duration_s, target_explicit, "
    " source_reference, request_kind, requested_by_user_id, state, track_id) "
    "VALUES (:id, :title, CAST(:artists AS jsonb), NULL, :duration_s, NULL, "
    " :source_reference, :request_kind, :user_id, 'queued', NULL) "
    "ON CONFLICT DO NOTHING RETURNING id"
)

_POINT_ITEM_AT_CASE = text(
    "UPDATE lastfm_loved_item SET resolution_id = :resolution_id, updated_at = now() "
    "WHERE user_id = :user_id AND artist_key = :artist_key AND title_key = :title_key "
    "AND resolution_state = 'pending_resolution'"
)


@dataclass(frozen=True)
class OpenedCase:
    case_id: uuid.UUID
    state: str
    created: bool


class _ItemNoLongerPendingError(Exception):
    """El ítem salió de `pending_resolution` mientras tanto: la transacción se deshace entera."""


class _CaseNoLongerOpenError(Exception):
    """El expediente ya no estaba abierto: se deshace la transacción por coherencia con M20."""


class LovedCaseStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def find_open_case(self, item: LovedItem) -> OpenedCase | None:
        """El expediente abierto propio del ítem, sin crear nada."""
        lookup = {"user_id": item.user_id, "source_reference": loved_source_reference(item)}
        async with self._engine.connect() as connection:
            existing = (await connection.execute(_OWN_OPEN_CASE, lookup)).first()
        if existing is None:
            return None
        return OpenedCase(existing.id, existing.state, created=False)

    async def closed_case_pick(self, item: LovedItem, case_id: uuid.UUID) -> uuid.UUID | None:
        """La pista elegida del expediente `case_id` si es de `item.user_id` y está resuelto; si no, `None`."""
        lookup = {
            "id": case_id,
            "user_id": item.user_id,
            "resolved_manual": ResolutionState.RESOLVED_MANUAL.value,
            "resolved_auto": ResolutionState.RESOLVED_AUTO.value,
        }
        async with self._engine.connect() as connection:
            closed = (await connection.execute(_OWN_CLOSED_CASE_PICK, lookup)).first()
        return None if closed is None else closed.track_id

    async def expire_own_case(self, item: LovedItem, case_id: uuid.UUID) -> bool:
        """Caduca el expediente abierto de `item.user_id` cuando una etapa gratuita ya resuelve el ítem."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_EXPIRE_OWN_CASE, {"id": case_id, "user_id": item.user_id})
            return result.rowcount > 0

    async def expire_with_mapping(self, item: LovedItem, case_id: uuid.UUID, hit: FreeHit) -> bool:
        """Caduca el expediente propio `case_id` porque el mapeo de otro expediente ya resuelve el ítem.

        `False` si el expediente no es de `item.user_id` o ya no estaba abierto: `adopt_resolved_mapping` no filtra
        por usuario, así que la propiedad se comprueba aquí, en la misma transacción. Un `needs_choice` se caduca
        directamente porque `adopt_resolved_mapping` sólo caduca `queued`/`transient_failure` y lo dejaría abierto.
        """
        if hit.via != "mapping" or hit.mapped_resolution_id is None:
            raise ValueError("expire_with_mapping exige un FreeHit por mapeo con mapped_resolution_id")
        try:
            async with self._engine.begin() as connection:
                owned = (
                    await connection.execute(_LOCK_OWN_OPEN_CASE, {"id": case_id, "user_id": item.user_id})
                ).first()
                if owned is None:
                    raise _CaseNoLongerOpenError
                if owned.state == _NEEDS_CHOICE_STATE:
                    expired = await connection.execute(_EXPIRE_OWN_CASE, {"id": case_id, "user_id": item.user_id})
                    return expired.rowcount == 1
                adopted = await adopt_resolved_mapping(
                    connection,
                    resolution_id=case_id,
                    mapped_resolution_id=hit.mapped_resolution_id,
                    track_id=hit.track_id,
                )
                if adopted == _CASE_NOT_OPEN:
                    raise _CaseNoLongerOpenError
                return True
        except _CaseNoLongerOpenError:
            return False

    async def open_case(self, item: LovedItem, *, duration_s: int | None = None) -> OpenedCase | None:
        """Devuelve el expediente abierto del ítem, o `None` si el ítem ya no está pendiente (nada se crea)."""
        try:
            async with self._engine.begin() as connection:
                opened = await _find_or_create(connection, item, duration_s)
                result = await connection.execute(
                    _POINT_ITEM_AT_CASE,
                    {
                        "resolution_id": opened.case_id,
                        "user_id": item.user_id,
                        "artist_key": item.artist_key,
                        "title_key": item.title_key,
                    },
                )
                if result.rowcount == 0:
                    raise _ItemNoLongerPendingError
                return opened
        except _ItemNoLongerPendingError:
            return None


async def _find_or_create(connection: AsyncConnection, item: LovedItem, duration_s: int | None) -> OpenedCase:
    source_reference = loved_source_reference(item)
    lookup = {"user_id": item.user_id, "source_reference": source_reference}
    existing = (await connection.execute(_OWN_OPEN_CASE, lookup)).first()
    if existing is not None:
        return OpenedCase(existing.id, existing.state, created=False)
    new_id = uuid.uuid4()
    inserted = (
        await connection.execute(
            _INSERT_LOVED_CASE,
            {
                "id": new_id,
                "title": item.title,
                "artists": json.dumps([item.artist_name]),
                "duration_s": duration_s,
                "source_reference": source_reference,
                "request_kind": RequestKind.LOVED_SYNC.value,
                "user_id": item.user_id,
            },
        )
    ).first()
    if inserted is not None:
        return OpenedCase(new_id, "queued", created=True)
    # Carrera: otro proceso abrió el expediente entre la lectura y la inserción.
    raced = (await connection.execute(_OWN_OPEN_CASE, lookup)).first()
    if raced is None:
        # El expediente se cerró entre el conflicto y la relectura; el siguiente intento lo reabre.
        raise _ItemNoLongerPendingError
    return OpenedCase(raced.id, raced.state, created=False)
