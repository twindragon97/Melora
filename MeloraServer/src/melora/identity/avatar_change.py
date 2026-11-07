"""Foto de perfil: subir, quitar y leer (M24a-1b S4, m24a-users §2.3, B8).

Orden de una subida: el fichero nuevo se escribe **antes** de la transacción, con un `file_key` nuevo; en una
sola transacción se hace el `upsert` de `user_avatar` y la auditoría; y el fichero anterior se borra **después**
del `COMMIT`. Si la transacción falla se borra el nuevo y el anterior sigue siendo el que sirve la fila. Un
borrado que falla no se propaga: el barrido de huérfanos (`avatar_sweep.py`) lo recoge.

Nunca se registra el contenido ni el nombre del fichero. Un error de SQLAlchemy lleva los parámetros de la
sentencia, así que el llamante recibe `DatabaseUnavailableError` con mensaje fijo.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
    PersonalField,
)
from melora.audit.store import record
from melora.identity.profile_change import AccountUnavailable
from melora.media.avatar_files import (
    InvalidAvatarKeyError,
    delete_avatar_file,
    read_avatar_file,
    write_avatar_file,
)
from melora.media.avatar_key import avatar_version_of, new_avatar_file_key
from melora.media.image_decode import ProcessedAvatar
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_LOCK_USER_SQL = text("SELECT status FROM app_user WHERE id = :user_id FOR UPDATE")
_SELECT_CURRENT_FOR_UPDATE_SQL = text(
    "SELECT file_key FROM user_avatar WHERE user_id = :user_id FOR UPDATE"
)
_UPSERT_SQL = text(
    "INSERT INTO user_avatar (user_id, file_key, content_type, width, height, bytes, updated_at) "
    "VALUES (:user_id, :file_key, :content_type, :width, :height, :bytes, :now) "
    "ON CONFLICT (user_id) DO UPDATE SET file_key = EXCLUDED.file_key, "
    "content_type = EXCLUDED.content_type, width = EXCLUDED.width, height = EXCLUDED.height, "
    "bytes = EXCLUDED.bytes, updated_at = EXCLUDED.updated_at"
)
_DELETE_RETURNING_SQL = text("DELETE FROM user_avatar WHERE user_id = :user_id RETURNING file_key")
_SELECT_FOR_READ_SQL = text("SELECT file_key, content_type FROM user_avatar WHERE user_id = :user_id")


@dataclass(frozen=True, slots=True)
class AvatarReplaced:
    avatar_version: str


@dataclass(frozen=True, slots=True)
class AvatarRemoved:
    """También cuando no había avatar: quitarlo es idempotente."""


@dataclass(frozen=True, slots=True)
class StoredAvatar:
    content: bytes
    content_type: str


@dataclass(frozen=True, slots=True)
class _PreviousAvatar:
    file_key: str | None


class _TransactionProgress:
    """Hasta dónde llegó la transacción cuando algo falló (M1 de la revisión de M24a-1b).

    Sólo si el fallo ocurrió antes de pedir el `COMMIT` se sabe que la fila no apunta al fichero nuevo y se
    puede borrar. Si el `COMMIT` ya se pidió y no se sabe si llegó, borrar el fichero nuevo podría dejar la fila
    apuntando a nada; ahí no se borra nada y decide el barrido, que pregunta a la base de datos.
    """

    def __init__(self) -> None:
        self.commit_requested = False
        self.committed = False
        self.previous_key: str | None = None


ReplaceResult = Union[AvatarReplaced, AccountUnavailable]
RemoveResult = Union[AvatarRemoved, AccountUnavailable]


class AvatarService:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        artwork_root: Path,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._artwork_root = artwork_root
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def replace(
        self, *, user_id: UUID, session_id: UUID, avatar: ProcessedAvatar
    ) -> ReplaceResult:
        new_key = new_avatar_file_key()
        try:
            await asyncio.to_thread(write_avatar_file, self._artwork_root, new_key, avatar.content)
        except OSError as exc:
            raise DatabaseUnavailableError("No se pudo guardar el avatar: el disco falló.") from exc
        progress = _TransactionProgress()
        try:
            outcome = await self._upsert(
                user_id=user_id, session_id=session_id, new_key=new_key, avatar=avatar, progress=progress
            )
        except (OSError, SQLAlchemyError) as exc:
            if progress.committed:
                # Guardado de verdad; falló el cierre de la conexión. No se devuelve un 503 por algo hecho.
                logger.warning("me.avatar: el cierre de la conexión falló tras el COMMIT; el avatar está guardado")
                if progress.previous_key is not None:
                    await self._delete_quietly(progress.previous_key)
                return AvatarReplaced(avatar_version=avatar_version_of(new_key))
            if not progress.commit_requested:
                await self._delete_quietly(new_key)
            raise DatabaseUnavailableError(
                "No se pudo guardar el avatar: la base de datos no respondió."
            ) from exc
        except BaseException:
            if not progress.commit_requested:
                await self._delete_quietly(new_key)
            raise
        if isinstance(outcome, AccountUnavailable):
            await self._delete_quietly(new_key)
            return outcome
        if outcome.file_key is not None:
            await self._delete_quietly(outcome.file_key)
        return AvatarReplaced(avatar_version=avatar_version_of(new_key))

    async def remove(self, *, user_id: UUID, session_id: UUID) -> RemoveResult:
        progress = _TransactionProgress()
        try:
            outcome = await self._delete_row(user_id=user_id, session_id=session_id, progress=progress)
        except (OSError, SQLAlchemyError) as exc:
            if progress.committed:
                logger.warning("me.avatar: el cierre de la conexión falló tras el COMMIT; el avatar está quitado")
                if progress.previous_key is not None:
                    await self._delete_quietly(progress.previous_key)
                return AvatarRemoved()
            raise DatabaseUnavailableError(
                "No se pudo quitar el avatar: la base de datos no respondió."
            ) from exc
        if isinstance(outcome, AccountUnavailable):
            return outcome
        if outcome.file_key is not None:
            await self._delete_quietly(outcome.file_key)
        return AvatarRemoved()

    async def read(self, user_id: UUID) -> StoredAvatar | None:
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_FOR_READ_SQL, {"user_id": user_id})
                ).mappings().first()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el avatar: la base de datos no respondió."
            ) from exc
        if row is None:
            return None
        try:
            content = await asyncio.to_thread(read_avatar_file, self._artwork_root, row["file_key"])
        except (FileNotFoundError, InvalidAvatarKeyError):
            # Sin fichero, o con una clave que el CHECK de la tabla ya impide: se trata como «no hay».
            logger.warning("me.avatar: la fila de avatar no tiene un fichero utilizable")
            return None
        return StoredAvatar(content=content, content_type=row["content_type"])

    async def _upsert(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        new_key: str,
        avatar: ProcessedAvatar,
        progress: _TransactionProgress,
    ) -> Union[_PreviousAvatar, AccountUnavailable]:
        async with self._engine.connect() as connection:
            async with connection.begin():
                user = (await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})).mappings().first()
                if user is None or user["status"] != "active":
                    return AccountUnavailable()
                current = (
                    await connection.execute(_SELECT_CURRENT_FOR_UPDATE_SQL, {"user_id": user_id})
                ).mappings().first()
                await connection.execute(
                    _UPSERT_SQL,
                    {
                        "user_id": user_id,
                        "file_key": new_key,
                        "content_type": avatar.content_type,
                        "width": avatar.width,
                        "height": avatar.height,
                        "bytes": len(avatar.content),
                        "now": self._now(),
                    },
                )
                await self._audit(connection, user_id=user_id, session_id=session_id)
                progress.previous_key = None if current is None else current["file_key"]
                progress.commit_requested = True  # lo siguiente que ocurre es el COMMIT de `begin()`
            progress.committed = True
        return _PreviousAvatar(file_key=progress.previous_key)

    async def _delete_row(
        self, *, user_id: UUID, session_id: UUID, progress: _TransactionProgress
    ) -> Union[_PreviousAvatar, AccountUnavailable]:
        async with self._engine.connect() as connection:
            async with connection.begin():
                user = (await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})).mappings().first()
                if user is None or user["status"] != "active":
                    return AccountUnavailable()
                removed = (
                    await connection.execute(_DELETE_RETURNING_SQL, {"user_id": user_id})
                ).mappings().first()
                if removed is None:
                    return _PreviousAvatar(file_key=None)
                await self._audit(connection, user_id=user_id, session_id=session_id)
                progress.previous_key = removed["file_key"]
            progress.committed = True
        return _PreviousAvatar(file_key=progress.previous_key)

    @staticmethod
    async def _audit(connection, *, user_id: UUID, session_id: UUID) -> None:  # type: ignore[no-untyped-def]
        actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
        # `record` y no `best_effort_audit`: si la entrada falla, el cambio entero se deshace.
        await record(
            connection,
            AuditEntry(
                action=AuditAction.USERS_PROFILE_CHANGED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=actor,
                change_summary=ChangeSummary.personal_field_changed(PersonalField.AVATAR),
            ),
        )

    async def _delete_quietly(self, file_key: str) -> None:
        try:
            await asyncio.to_thread(delete_avatar_file, self._artwork_root, file_key)
        except (OSError, ValueError):
            # Un fichero que sobra es basura que el barrido recoge; no debe tumbar una petición ya hecha.
            logger.warning("me.avatar: no se pudo borrar un fichero de avatar; lo recogerá el barrido")
