"""Auditoría y tope diario de «Download sobre un resultado externo» (ADR-0020 §5.2, §6.2).

Son las piezas que usa la materialización (S17); ninguna abre su propia
transacción. Las dos escrituras reciben la conexión **del llamador** y usan
`store.record` (estricto, no `best_effort_audit`): si la entrada falla, se
deshace la materialización entera. Afirmar una identidad sobre la pool global
sin rastro es justo lo que ADR-0020 §5.2 prohíbe.

**Una fila por clic aceptado, sea R0 o RS.** El tope cuenta las dos acciones
sumadas; contar solo las altas dejaba un oráculo en el borde del tope (§6.2).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit import store
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    VideoId,
)
from melora.platform.errors import MeloraError

#: 100 por defecto y sin "sin tope": condición de la auditoría de seguridad
#: (ADR-0020 §6.2, desviación consciente del precedente de D-57).
DEFAULT_SEARCH_RESULT_DAILY_CAP = 100

SEARCH_RESULT_CAP_WINDOW = timedelta(hours=24)

#: Código estable del cuerpo de la respuesta; el cliente lo distingue de `network`.
SEARCH_RESULT_DAILY_CAP_ERROR_CODE = "search_result_daily_cap_reached"
SEARCH_RESULT_DAILY_CAP_HTTP_STATUS = 429

_COUNTED_ACTIONS = (
    AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED.value,
    AuditAction.CATALOG_SEARCH_RESULT_REUSED.value,
)

# Ventana deslizante abierta por abajo: una fila de exactamente 24 h ya no cuenta.
_COUNT_SQL = text(
    "SELECT count(*) FROM audit_event "
    "WHERE actor_user_id = :user_id "
    "AND action IN (:confirmed, :reused) "
    "AND occurred_at > :window_start"
)

_OLDEST_COUNTED_SQL = text(
    "SELECT min(occurred_at) FROM audit_event "
    "WHERE actor_user_id = :user_id "
    "AND action IN (:confirmed, :reused) "
    "AND occurred_at > :window_start"
)


class SearchResultDailyCapReachedError(MeloraError):
    """El usuario ya hizo `limit` Downloads sobre resultados externos en 24 h.

    El mismo error en R0 y en RS, para que la respuesta no distinga caminos.
    """

    code = SEARCH_RESULT_DAILY_CAP_ERROR_CODE
    http_status = SEARCH_RESULT_DAILY_CAP_HTTP_STATUS

    def __init__(self, *, limit: int) -> None:
        super().__init__(f"Tope diario de descargas de resultados externos alcanzado: {limit}.")
        self.limit = limit


async def count_search_result_downloads(
    connection: AsyncConnection, user_id: UUID, now: datetime
) -> int:
    """Entradas de las dos acciones del usuario en las 24 h anteriores a `now`."""
    result = await connection.execute(
        _COUNT_SQL,
        {
            "user_id": user_id,
            "confirmed": _COUNTED_ACTIONS[0],
            "reused": _COUNTED_ACTIONS[1],
            "window_start": now - SEARCH_RESULT_CAP_WINDOW,
        },
    )
    return int(result.scalar_one())


async def next_search_result_slot_at(
    connection: AsyncConnection, user_id: UUID, now: datetime
) -> datetime | None:
    """Cuándo caduca la fila contada más antigua de la ventana (= cuándo queda un
    hueco). `None` si no hay ninguna fila en la ventana.
    """
    result = await connection.execute(
        _OLDEST_COUNTED_SQL,
        {
            "user_id": user_id,
            "confirmed": _COUNTED_ACTIONS[0],
            "reused": _COUNTED_ACTIONS[1],
            "window_start": now - SEARCH_RESULT_CAP_WINDOW,
        },
    )
    oldest = result.scalar_one()
    return None if oldest is None else oldest + SEARCH_RESULT_CAP_WINDOW


async def ensure_under_search_result_cap(
    connection: AsyncConnection, user_id: UUID, now: datetime, *, limit: int
) -> None:
    """Lanza `SearchResultDailyCapReachedError` si el usuario ya está en su tope."""
    if await count_search_result_downloads(connection, user_id, now) >= limit:
        raise SearchResultDailyCapReachedError(limit=limit)


async def record_search_result_confirmed(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    session_id: UUID | None,
    track_id: UUID,
    video_id: str,
) -> None:
    """Alta RS: el clic creó la identidad. En la transacción de `connection`."""
    await _record(
        connection,
        AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED,
        user_id=user_id,
        session_id=session_id,
        track_id=track_id,
        video_id=video_id,
    )


async def record_search_result_reused(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    session_id: UUID | None,
    track_id: UUID,
    video_id: str,
) -> None:
    """Reutilización R0 (incluido el RS que perdió la carrera). No afirma identidad."""
    await _record(
        connection,
        AuditAction.CATALOG_SEARCH_RESULT_REUSED,
        user_id=user_id,
        session_id=session_id,
        track_id=track_id,
        video_id=video_id,
    )


async def _record(
    connection: AsyncConnection,
    action: AuditAction,
    *,
    user_id: UUID,
    session_id: UUID | None,
    track_id: UUID,
    video_id: str,
) -> None:
    actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
    await store.record(
        connection,
        AuditEntry(
            action=action,
            outcome=AuditOutcome.SUCCEEDED,
            actor=actor,
            resource=AuditResource(AuditResourceType.TRACK, track_id),
            change_summary=ChangeSummary.search_result(VideoId(video_id)),
        ),
    )


async def record_mix_candidate_created(
    connection: AsyncConnection, *, track_id: UUID, video_id: str
) -> None:
    """Alta desde el generador de mixes, con actor de sistema (ADR-0036 punto 15)."""
    await _record_mix_candidate(
        connection, AuditAction.CATALOG_MIX_CANDIDATE_CREATED, track_id, video_id
    )


async def record_mix_candidate_reused(
    connection: AsyncConnection, *, track_id: UUID, video_id: str
) -> None:
    """El `video_id` del candidato ya tenía pista: se reutiliza, también como sistema."""
    await _record_mix_candidate(
        connection, AuditAction.CATALOG_MIX_CANDIDATE_REUSED, track_id, video_id
    )


async def record_loved_sync_created(
    connection: AsyncConnection, *, track_id: UUID, video_id: str
) -> None:
    """Alta desde la sincronización de loved de Last.fm, con actor de sistema (D-316 Q2)."""
    await _record_mix_candidate(
        connection, AuditAction.CATALOG_LOVED_SYNC_CREATED, track_id, video_id
    )


async def record_loved_sync_reused(
    connection: AsyncConnection, *, track_id: UUID, video_id: str
) -> None:
    """El `video_id` del loved ya tenía pista: se reutiliza, también como sistema."""
    await _record_mix_candidate(
        connection, AuditAction.CATALOG_LOVED_SYNC_REUSED, track_id, video_id
    )


async def _record_mix_candidate(
    connection: AsyncConnection, action: AuditAction, track_id: UUID, video_id: str
) -> None:
    # Acciones propias y no las de búsqueda: esas cuentan para el tope diario de
    # un usuario y esto no es un clic suyo. Con actor de sistema `actor_user_id`
    # es NULL, así que además no cuenta para el tope de nadie.
    await store.record(
        connection,
        AuditEntry(
            action=action,
            outcome=AuditOutcome.SUCCEEDED,
            actor=AuditActor.system(),
            resource=AuditResource(AuditResourceType.TRACK, track_id),
            change_summary=ChangeSummary.search_result(VideoId(video_id)),
        ),
    )
