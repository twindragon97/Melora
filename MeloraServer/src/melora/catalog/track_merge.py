"""Ejecutar el merge de dos pistas (M24d S7a, spec m24d-merge §2.3, §3.2 y §4.5).

Una transaccion y una conexion, en este orden: (1) la ruta genera el `merge_id` y bloquea las dos filas de
`track` en orden de id con `lock_timeout`; (2) escribe la auditoria `catalog.track.merged` con ese `merge_id`, que
la funcion exige (H2); (3) llama a `catalog_merge_tracks`, que hace el resto, **incluida la cancelacion del job**
(`melora_app` solo tiene `SELECT` sobre `acquisition_job`). Si cualquier paso falla se deshace todo, auditoria y
cancelacion incluidas: «Nothing was changed».

Traduccion de errores por `SQLSTATE` (§3.2). Nunca se registra ni se devuelve el mensaje ni el detalle de
PostgreSQL (H8): solo la clase de la excepcion y el `SQLSTATE`.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_actor import require_active_with
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    CatalogKind,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
_LOCK_TRACKS_SQL = text("SELECT id, merged_into_id FROM public.track WHERE id IN (:a, :b) ORDER BY id FOR UPDATE")
_MERGE_SQL = text(
    "SELECT merge_id, audio_outcome, download_cancelled FROM public.catalog_merge_tracks("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)

_LOCK_NOT_AVAILABLE = "55P03"
#: Un interbloqueo es, para el admin, lo mismo que un `lock_timeout`: esta ocupado, reintenta. PostgreSQL aborta
#: una de las dos transacciones; el orden `app_user` -> `track` de esta ruta es opuesto al de los escritores de S5.
_DEADLOCK_DETECTED = "40P01"
_MISSING_AUDIT = "P0M20"
_INVALID_ARGUMENTS = "P0M21"
_STALE = "P0M10"
_INTEGRITY = "P0M23"
#: Solo `catalog_merge_artists` lo levanta (MBID distinto, paso 5); la de pistas nunca, asi que la tabla sigue
#: siendo la misma para los dos caminos (§3.2).
_MBID_CONFLICT = "P0M11"


class TrackMergeDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no esta activo o perdio `catalog.correct`."""


class MergeTrackNotFoundError(Exception):
    """Alguna de las dos pistas no existe."""


class MergeSameTrackError(ValueError):
    """Las dos ids son la misma."""


class MergeStaleError(Exception):
    """Alguna de las dos ya esta fusionada (incluye repetir la peticion)."""


class MergeBusyError(Exception):
    """`lock_timeout` o interbloqueo al bloquear las filas. Lleva solo el `SQLSTATE` (H8: nunca el mensaje)."""

    def __init__(self, sqlstate: str | None = None) -> None:
        super().__init__()
        self.sqlstate = sqlstate


class MergeInvalidRequestError(Exception):
    """La funcion rechazo los argumentos (`P0M21`)."""


class MergeConflictError(Exception):
    """Error de integridad capturado por la funcion (`P0M23`); no se cambio nada."""


class MergeMbidConflictError(Exception):
    """Los dos artistas tienen MBID distinto (`P0M11`): no son el mismo artista, no se cambio nada."""


class MergeAuditMissingError(Exception):
    """La funcion no hallo la auditoria de la transaccion (`P0M20`): un defecto, no una condicion del usuario."""


@dataclass(frozen=True, slots=True)
class MergeResult:
    merge_id: UUID
    survivor_id: UUID
    audio_outcome: str
    download_cancelled: bool


def sqlstate_of(error: BaseException) -> str | None:
    """El `SQLSTATE` de un error del driver, buscado en `orig` y en su causa. Nunca el mensaje."""
    original = getattr(error, "orig", None)
    for candidate in (original, getattr(original, "__cause__", None)):
        for attribute in ("sqlstate", "pgcode"):
            value = getattr(candidate, attribute, None)
            if value:
                return value
    return None


class TrackMerge:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def merge(
        self,
        *,
        actor_user_id: UUID,
        actor_session_id: UUID,
        absorbed_id: UUID,
        survivor_id: UUID,
        reason: str | None,
    ) -> MergeResult:
        if absorbed_id == survivor_id:
            raise MergeSameTrackError(str(absorbed_id))
        merge_id = uuid4()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.CATALOG_CORRECT,
                        TrackMergeDeniedError,
                    )
                    locked = (
                        await connection.execute(_LOCK_TRACKS_SQL, {"a": absorbed_id, "b": survivor_id})
                    ).all()
                    if len(locked) != 2:
                        raise MergeTrackNotFoundError(f"{absorbed_id}:{survivor_id}")
                    if any(row.merged_into_id is not None for row in locked):
                        raise MergeStaleError(f"{absorbed_id}:{survivor_id}")
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.CATALOG_TRACK_MERGED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            resource=AuditResource(AuditResourceType.TRACK, str(absorbed_id)),
                            change_summary=ChangeSummary.catalog_merged(
                                merge_id, CatalogKind.TRACK, absorbed_id, survivor_id
                            ),
                        ),
                    )
                    row = (
                        await connection.execute(
                            _MERGE_SQL,
                            {
                                "merge_id": str(merge_id),
                                "absorbed": str(absorbed_id),
                                "survivor": str(survivor_id),
                                "reason": reason,
                            },
                        )
                    ).one()
        except SQLAlchemyError as exc:
            translated = _translate(exc)
            # Solo el error generico conserva la causa (la ruta registra su clase y `SQLSTATE`); los de dominio
            # no arrastran el mensaje de PostgreSQL (H8).
            raise translated from (exc if isinstance(translated, DatabaseUnavailableError) else None)
        except OSError as exc:
            raise DatabaseUnavailableError("No se pudo fusionar: la base de datos no respondio.") from exc
        return MergeResult(
            merge_id=row.merge_id,
            survivor_id=survivor_id,
            audio_outcome=row.audio_outcome,
            download_cancelled=row.download_cancelled,
        )


def is_busy(error: BaseException) -> bool:
    """`lock_timeout` o interbloqueo: para el admin, lo mismo, está ocupado. Lo comparten las rutas de catálogo."""
    return sqlstate_of(error) in (_LOCK_NOT_AVAILABLE, _DEADLOCK_DETECTED)


def _translate(error: SQLAlchemyError) -> Exception:
    """Sin `from error.orig` ni mensaje: el detalle de PostgreSQL no sale (H8)."""
    state = sqlstate_of(error)
    if is_busy(error):
        return MergeBusyError(state)
    if state == _STALE:
        return MergeStaleError()
    if state == _INVALID_ARGUMENTS:
        return MergeInvalidRequestError()
    if state == _MBID_CONFLICT:
        return MergeMbidConflictError()
    if state == _INTEGRITY:
        return MergeConflictError()
    if state == _MISSING_AUDIT:
        return MergeAuditMissingError()
    return DatabaseUnavailableError("No se pudo fusionar: la base de datos no respondio o no se pudo auditar.")
