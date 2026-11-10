"""Lectura de la cola global de descargas para el admin (M24c-1 S1, spec m24c §0.4 y §1.3).

Solo lectura y solo agregados: nunca devuelve una fila de job ni una pista. Una
sola transacción `REPEATABLE READ, READ ONLY` para que las cifras, las cuentas y
el planificador cuadren entre sí.

Un job compartido cuenta **una vez** en las cifras (se agrupa por job) y **una vez
en cada cuenta** que lo pide; el resumen por cuenta no dice con quién lo comparte
(D-343 P1).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.models import RETRYABLE_FAILURES
from melora.data.versioned_read import consistent_read
from melora.media.avatar_key import avatar_version_of
from melora.platform.errors import DatabaseUnavailableError

BrakeState = Literal["none", "active", "recovering"]
AccountTag = Literal["active", "queued"]

#: Techo de `max_parallel_jobs` que el admin podrá fijar (M24c-3). Hasta que la 0067 añada
#: el `CHECK 1..4` es una constante del contrato, no un dato de la base.
MAX_PARALLEL_JOBS_LIMIT = 4

# Un job vivo es el que ocupa la cola: en curso o esperando. `awaiting_pick` queda fuera
# a propósito, espera al usuario y no a la cola (D-33).
_RUNNING_STATES_SQL = "('downloading', 'validating')"
_WAITING_STATES_SQL = "('requested', 'resolving', 'queued', 'paused')"
_RETRYABLE_SQL = "(" + ", ".join(f"'{failure.value}'" for failure in sorted(RETRYABLE_FAILURES)) + ")"

# Se agrupa por job para que un job con varios solicitantes cuente una sola vez. El
# `LEFT JOIN` conserva un `downloading` sin solicitantes: Downloading no exige nadie detrás.
_STATS_SQL = text(
    "SELECT "
    f"  count(*) FILTER (WHERE state IN {_RUNNING_STATES_SQL}) AS downloading, "
    f"  count(*) FILTER (WHERE state IN {_WAITING_STATES_SQL} AND has_live_requester) AS queued, "
    "  count(*) FILTER (WHERE state = 'failed' AND has_non_cancelled_requester) AS failed, "
    "  count(*) FILTER (WHERE state = 'failed' AND has_non_cancelled_requester "
    f"                   AND failure_class IN {_RETRYABLE_SQL}) AS retryable_failed "
    "FROM ("
    "  SELECT j.state, j.failure_class, "
    "    coalesce(bool_or(jr.state IN ('active', 'paused')), false) AS has_live_requester, "
    "    coalesce(bool_or(jr.state <> 'cancelled'), false) AS has_non_cancelled_requester "
    "  FROM acquisition_job j LEFT JOIN job_requester jr ON jr.job_id = j.id "
    f"  WHERE j.state IN {_RUNNING_STATES_SQL} OR j.state IN {_WAITING_STATES_SQL} "
    "    OR j.state = 'failed' "
    "  GROUP BY j.id"
    ") per_job"
)

_ACCOUNTS_SQL = text(
    "SELECT u.id, u.username, u.display_name, a.file_key AS avatar_file_key, "
    "  count(DISTINCT j.id) AS jobs, "
    f"  bool_or(j.state IN {_RUNNING_STATES_SQL}) AS is_downloading "
    "FROM job_requester jr "
    "JOIN acquisition_job j ON j.id = jr.job_id "
    "JOIN app_user u ON u.id = jr.user_id "
    "LEFT JOIN user_avatar a ON a.user_id = u.id "
    "WHERE jr.state IN ('active', 'paused') "
    f"  AND (j.state IN {_RUNNING_STATES_SQL} OR j.state IN {_WAITING_STATES_SQL}) "
    "GROUP BY u.id, a.file_key "
    "ORDER BY is_downloading DESC, jobs DESC, lower(u.display_name), u.id"
)

# El olvido perezoso replica el de la reclamación (0037): el freno ya no existe aunque la
# fila siga con `brake_level > 0`.
_SCHEDULER_SQL = text(
    "SELECT max_parallel_jobs, admin_paused_at, brake_level, brake_until, brake_reason, "
    "  (brake_level > 0 AND brake_until <= now() "
    "   AND now() - greatest(brake_until, last_signal_at) "
    "       >= make_interval(secs => brake_decay_s)) AS brake_forgotten, "
    "  now() AS generated_at "
    "FROM acquisition_scheduler WHERE id = 1"
)


@dataclass(frozen=True, slots=True)
class QueueStats:
    downloading: int
    queued: int
    failed: int
    retryable_failed: int


@dataclass(frozen=True, slots=True)
class QueueAccount:
    user_id: uuid.UUID
    username: str
    display_name: str
    avatar_version: str | None
    jobs: int
    tag: AccountTag


@dataclass(frozen=True, slots=True)
class QueueBrake:
    state: BrakeState
    reason: str | None
    until: datetime | None


@dataclass(frozen=True, slots=True)
class AdminQueueSnapshot:
    stats: QueueStats
    accounts: list[QueueAccount]
    #: `admin_paused_at` es la única columna de pausa hasta la 0067 (M24c-2), que añade `admin_paused_by`.
    paused_at: datetime | None
    brake: QueueBrake
    max_parallel_jobs: int
    generated_at: datetime


def admin_queue_body(snapshot: AdminQueueSnapshot) -> dict[str, object]:
    """Cuerpo JSON de la cola de admin: un solo origen para el `GET` y para el evento de tiempo real."""
    stats = snapshot.stats
    return {
        "stats": {
            "downloading": stats.downloading,
            "queued": stats.queued,
            "failed": stats.failed,
            "retryable_failed": stats.retryable_failed,
        },
        "accounts": [
            {
                "user_id": str(account.user_id),
                "display_name": account.display_name,
                "username": account.username,
                "avatar_version": account.avatar_version,
                "jobs": account.jobs,
                "tag": account.tag,
            }
            for account in snapshot.accounts
        ],
        # `paused_by` es siempre null en M24c-1: la columna `admin_paused_by` llega con la 0067
        # (M24c-2), que además cambia su forma a {user_id, display_name} o {deleted: true}.
        "pause": {
            "paused": snapshot.paused_at is not None,
            "paused_at": snapshot.paused_at.isoformat() if snapshot.paused_at else None,
            "paused_by": None,
        },
        "brake": {
            "state": snapshot.brake.state,
            "reason": snapshot.brake.reason,
            "until": snapshot.brake.until.isoformat() if snapshot.brake.until else None,
        },
        "max_parallel_jobs": snapshot.max_parallel_jobs,
        "max_parallel_jobs_limit": MAX_PARALLEL_JOBS_LIMIT,
        "generated_at": snapshot.generated_at.isoformat(),
    }


def _brake_of(row: object) -> QueueBrake:
    level = row["brake_level"]  # type: ignore[index]
    until = row["brake_until"]  # type: ignore[index]
    if level == 0 or row["brake_forgotten"]:  # type: ignore[index]
        return QueueBrake(state="none", reason=None, until=None)
    is_active = until is not None and until > row["generated_at"]  # type: ignore[index]
    return QueueBrake(
        state="active" if is_active else "recovering",
        reason=row["brake_reason"],  # type: ignore[index]
        until=until,
    )


class AdminQueueReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read(self) -> AdminQueueSnapshot:
        try:
            async with consistent_read(self._engine) as connection:
                stats = (await connection.execute(_STATS_SQL)).mappings().one()
                accounts = (await connection.execute(_ACCOUNTS_SQL)).mappings().all()
                scheduler = (await connection.execute(_SCHEDULER_SQL)).mappings().one()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la cola de descargas: la base de datos no respondió."
            ) from exc
        return AdminQueueSnapshot(
            stats=QueueStats(
                downloading=stats["downloading"],
                queued=stats["queued"],
                failed=stats["failed"],
                retryable_failed=stats["retryable_failed"],
            ),
            accounts=[
                QueueAccount(
                    user_id=row["id"],
                    username=row["username"],
                    display_name=row["display_name"],
                    avatar_version=None
                    if row["avatar_file_key"] is None
                    else avatar_version_of(row["avatar_file_key"]),
                    jobs=row["jobs"],
                    tag="active" if row["is_downloading"] else "queued",
                )
                for row in accounts
            ],
            paused_at=scheduler["admin_paused_at"],
            brake=_brake_of(scheduler),
            max_parallel_jobs=scheduler["max_parallel_jobs"],
            generated_at=scheduler["generated_at"],
        )
