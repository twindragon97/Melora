"""Ficha de una cuenta en la cola de descargas del admin (M24c-4 S5a, spec m24c §4.2).

Solo lectura. Los jobs de la ficha son los mismos que cuenta `jobs` en la lista de la cola:
se reutilizan sus predicados (`_RUNNING_STATES_SQL`, `_WAITING_STATES_SQL` y
`jr.state IN ('active', 'paused')`), de modo que «N jobs» y las filas de la ficha coinciden.

El `state` que sale es el del **job** (en curso -> `downloading`, esperando -> `queued`), nunca
la proyección visible de la fila del usuario: la pausa propia es estado privado (Q5). Por la
misma razón el cuerpo no lleva solicitantes, otras cuentas, `origin` ni `version`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_queue import _RUNNING_STATES_SQL, _WAITING_STATES_SQL
from melora.acquisition.models import JobPhase, JobState
from melora.acquisition.progress_projection import project_job_progress
from melora.acquisition.store import read_job_attempts
from melora.data.versioned_read import consistent_read
from melora.platform.errors import DatabaseUnavailableError

if TYPE_CHECKING:
    from melora.realtime.progress_cache import ProgressCache

AccountJobState = Literal["downloading", "queued"]

_RUNNING_JOB_STATES = frozenset({JobState.DOWNLOADING, JobState.VALIDATING})

_ACCOUNT_SQL = text("SELECT id, username, display_name FROM app_user WHERE id = :user_id")

# Orden de la spec §4.2: Downloading primero; en Queued, con prioridad de admin primero y luego
# el orden de la cola de **esa cuenta** (ADR-0028 §5.2, el mismo `ORDER BY` que las filas de
# Downloads: rango local, lote reciente primero, fecha de petición, desempate por job).
_ACCOUNT_JOBS_SQL = text(
    "SELECT j.id AS job_id, j.track_id, j.state, j.phase, j.bytes_done, j.bytes_total, "
    "  (j.admin_priority IS NOT NULL) AS is_prioritised, t.title, ar.name AS artist "
    "FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "JOIN track t ON t.id = j.track_id "
    # El artista principal, como el resto del catálogo: `track_artist` mezcla invitados y remezcladores.
    "LEFT JOIN artist ar ON ar.id = t.primary_artist_id "
    "WHERE jr.user_id = :user_id AND jr.state IN ('active', 'paused') "
    f"  AND (j.state IN {_RUNNING_STATES_SQL} OR j.state IN {_WAITING_STATES_SQL}) "
    f"ORDER BY (j.state IN {_RUNNING_STATES_SQL}) DESC, "
    "  (j.admin_priority IS NOT NULL) DESC, "
    "  jr.eff_local_rank ASC, "
    "  (jr.eff_bulk_created_at IS NULL) ASC, jr.eff_bulk_created_at DESC, "
    "  jr.eff_bulk_id ASC NULLS FIRST, "
    "  COALESCE(jr.loose_requested_at, jr.requested_at) ASC, "
    "  j.id ASC"
)

# Misma cuenta que la reserva de admin de la reclamación (0037): el olvido perezoso del freno
# (líneas ~147-155) y `cap`/`admin_limit` (líneas ~174-178). Hay hueco si `admin_limit > 0`.
_DOWNLOAD_NEXT_AVAILABLE_SQL = text(
    "SELECT least(floor(c.cap * s.admin_priority_max_share)::integer, c.cap - 1) > 0 "
    "FROM acquisition_scheduler s "
    "CROSS JOIN LATERAL (SELECT CASE WHEN s.brake_level > 0 AND NOT ("
    "  s.brake_until <= now() "
    "  AND now() - greatest(s.brake_until, s.last_signal_at) "
    "      >= make_interval(secs => s.brake_decay_s)) "
    "  THEN 1 ELSE s.max_parallel_jobs END AS cap) c "
    "WHERE s.id = 1"
)


@dataclass(frozen=True, slots=True)
class AccountRef:
    user_id: uuid.UUID
    display_name: str
    username: str


@dataclass(frozen=True, slots=True)
class AccountQueueJob:
    job_id: uuid.UUID
    track_id: uuid.UUID
    title: str
    artist: str
    job_state: JobState
    phase: JobPhase | None
    bytes_done: int
    bytes_total: int | None
    is_prioritised: bool
    #: Intento abierto del job; solo se lee para los que están en curso.
    open_attempt: int | None = None


@dataclass(frozen=True, slots=True)
class AccountQueueDetail:
    account: AccountRef
    jobs: list[AccountQueueJob]
    generated_at: datetime
    #: ¿Queda hueco de reserva de admin ahora mismo? Si no, «Download next» no tendría efecto.
    download_next_available: bool


def job_state_of(state: JobState) -> AccountJobState:
    """validating se pinta como downloading; requested/resolving/queued/paused, como queued."""
    return "downloading" if state in _RUNNING_JOB_STATES else "queued"


def _progress_body(job: AccountQueueJob, progress_cache: ProgressCache | None) -> dict[str, int | None]:
    if job.job_state is not JobState.DOWNLOADING or progress_cache is None:
        return {"bytes_done": job.bytes_done, "bytes_total": job.bytes_total}
    projected = project_job_progress(
        state=job.job_state,
        bytes_done=job.bytes_done,
        bytes_total=job.bytes_total,
        phase=job.phase,
        current_attempt=job.open_attempt,
        notice=progress_cache.get(job.job_id),
        notice_age_s=progress_cache.age_of(job.job_id),
    )
    return {"bytes_done": projected.bytes_done, "bytes_total": projected.bytes_total}


def admin_account_queue_body(
    detail: AccountQueueDetail,
    *,
    progress_cache: ProgressCache | None,
    artwork_of: Callable[[uuid.UUID], dict[str, object] | None],
) -> dict[str, object]:
    """Cuerpo JSON de la ficha: un solo origen para el `GET` y, más adelante, el evento.

    `artwork_of(track_id)` decide si la carátula sale firmada (el `GET`) o sin firmar (el evento).
    """
    return {
        "account": {
            "user_id": str(detail.account.user_id),
            "display_name": detail.account.display_name,
            "username": detail.account.username,
        },
        "jobs": [
            {
                "job_id": str(job.job_id),
                "track_id": str(job.track_id),
                "title": job.title,
                "artist": job.artist,
                "artwork": artwork_of(job.track_id),
                "state": job_state_of(job.job_state),
                "progress": _progress_body(job, progress_cache),
                "prioritised": job.is_prioritised,
            }
            for job in detail.jobs
        ],
        "download_next_available": detail.download_next_available,
        "generated_at": detail.generated_at.isoformat(),
    }


class AdminAccountQueueReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read(self, user_id: uuid.UUID) -> AccountQueueDetail | None:
        """La ficha de la cuenta, o `None` si no existe. Sin jobs vivos, `jobs == []`."""
        try:
            async with consistent_read(self._engine) as connection:
                account = (await connection.execute(_ACCOUNT_SQL, {"user_id": user_id})).mappings().first()
                if account is None:
                    return None
                rows = (await connection.execute(_ACCOUNT_JOBS_SQL, {"user_id": user_id})).mappings().all()
                running_ids = [
                    row["job_id"] for row in rows if JobState(row["state"]) in _RUNNING_JOB_STATES
                ]
                attempts = await read_job_attempts(connection, job_ids=running_ids)
                generated_at = (await connection.execute(text("SELECT now()"))).scalar_one()
                download_next_available = bool(
                    (await connection.execute(_DOWNLOAD_NEXT_AVAILABLE_SQL)).scalar_one()
                )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la cuenta de la cola de descargas: la base de datos no respondió."
            ) from exc
        return AccountQueueDetail(
            account=AccountRef(
                user_id=account["id"], display_name=account["display_name"], username=account["username"]
            ),
            jobs=[
                AccountQueueJob(
                    job_id=row["job_id"],
                    track_id=row["track_id"],
                    title=row["title"],
                    artist=row["artist"] or "",
                    job_state=JobState(row["state"]),
                    phase=JobPhase(row["phase"]) if row["phase"] else None,
                    bytes_done=row["bytes_done"],
                    bytes_total=row["bytes_total"],
                    is_prioritised=row["is_prioritised"],
                    open_attempt=attempts[row["job_id"]].open if row["job_id"] in attempts else None,
                )
                for row in rows
            ],
            generated_at=generated_at,
            download_next_available=download_next_available,
        )
