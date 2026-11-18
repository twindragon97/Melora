"""Ejecutar el merge de dos artistas (M24d-2 S12-3, spec m24d-merge §2.3 y §3.2).

Hermano de `track_merge.py` y con la misma forma: una transaccion y una conexion; se bloquean las dos filas de
`artist` en orden de id con `lock_timeout`, se escribe la auditoria `catalog.artist.merged` (que
`catalog_merge_artists` exige en la misma transaccion, `P0M20`) y se llama a la funcion, que hace el resto. Si algo
falla se deshace todo.

No se parametriza `TrackMerge`: las dos funciones SQL tienen columnas de retorno y tablas bloqueadas distintas. La
traduccion de errores si es la misma (`track_merge._translate`, que ya conoce `P0M11`), asi que las dos rutas
responden igual ante el mismo `SQLSTATE`. Nunca se registra ni se devuelve el mensaje de PostgreSQL (H8).
"""

from __future__ import annotations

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
from melora.catalog.track_merge import MergeResult, MergeStaleError, TrackMergeDeniedError, _translate
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
_LOCK_ARTISTS_SQL = text(
    "SELECT id, merged_into_id FROM public.artist WHERE id IN (:a, :b) ORDER BY id FOR UPDATE"
)
_MERGE_SQL = text(
    "SELECT merge_id FROM public.catalog_merge_artists("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)

# Un artista no tiene audio ni job de descarga que cancelar. El contrato §2.3 mantiene las dos claves para que la
# respuesta de pistas y la de artistas tengan la misma forma; por eso van fijas (una constante y un valor en línea) y no como un dato sin implementar.
_NO_AUDIO_OUTCOME = "none"


class MergeArtistNotFoundError(Exception):
    """Alguno de los dos artistas no existe."""


class MergeSameArtistError(ValueError):
    """Las dos ids son la misma."""


class ArtistMerge:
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
            raise MergeSameArtistError(str(absorbed_id))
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
                    # El orden por id evita interbloqueos entre dos merges que cruzan los mismos artistas.
                    locked = (
                        await connection.execute(_LOCK_ARTISTS_SQL, {"a": absorbed_id, "b": survivor_id})
                    ).all()
                    if len(locked) != 2:
                        raise MergeArtistNotFoundError(f"{absorbed_id}:{survivor_id}")
                    if any(row.merged_into_id is not None for row in locked):
                        raise MergeStaleError(f"{absorbed_id}:{survivor_id}")
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.CATALOG_ARTIST_MERGED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            resource=AuditResource(AuditResourceType.ARTIST, str(absorbed_id)),
                            change_summary=ChangeSummary.catalog_merged(
                                merge_id, CatalogKind.ARTIST, absorbed_id, survivor_id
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
            # Solo el error generico conserva la causa; los de dominio no arrastran el mensaje de PostgreSQL (H8).
            raise translated from (exc if isinstance(translated, DatabaseUnavailableError) else None)
        except OSError as exc:
            raise DatabaseUnavailableError("No se pudo fusionar: la base de datos no respondio.") from exc
        return MergeResult(
            merge_id=row.merge_id,
            survivor_id=survivor_id,
            audio_outcome=_NO_AUDIO_OUTCOME,
            download_cancelled=False,
        )
