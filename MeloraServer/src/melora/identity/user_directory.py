"""Lectura de las cuentas para la administración (M24a-2 S2, spec m24a-users §3.3).

Solo lectura. Devuelve lo que la lista y la ficha de `/admin/users` necesitan y
nada más: ni el hash de la contraseña, ni resúmenes de sujeto, ni nada de las
sesiones salvo cuándo se vio por última vez al usuario.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permissions import CATALOGUE_VALUES, Permission, Role
from melora.media.avatar_key import avatar_version_of
from melora.platform.errors import DatabaseUnavailableError

# `last_seen_at` es el máximo sobre **todas** las sesiones, revocadas incluidas:
# un usuario desactivado tiene todas revocadas y el diseño (01, «last seen 3
# days ago») aun así enseña cuándo se le vio.
#
# Orden de 01 / D01: Owner, Admin, Listener; dentro de cada rol las cuentas
# activas antes que las desactivadas, y por nombre de usuario sin distinguir
# mayúsculas (el `id` desempata para que el orden sea determinista).
_SELECT_COLUMNS = (
    "SELECT u.id, u.username, u.display_name, u.email, u.role, u.status, u.created_at, "
    "a.file_key AS avatar_file_key, "
    "(SELECT max(s.last_seen_at) FROM session s WHERE s.user_id = u.id) AS last_seen_at "
    "FROM app_user u LEFT JOIN user_avatar a ON a.user_id = u.id "
)
_SELECT_USERS_SQL = text(
    _SELECT_COLUMNS
    + "ORDER BY CASE u.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, "
    "(u.status = 'disabled'), lower(u.username), u.id"
)
_SELECT_USER_SQL = text(_SELECT_COLUMNS + "WHERE u.id = :user_id")
# Semántica de la tabla: una fila `granted = false` es una retirada.
_SELECT_REVOKED_SQL = text(
    "SELECT permission FROM user_permission_grant WHERE user_id = :user_id AND granted = false"
)


@dataclass(frozen=True, slots=True)
class DirectoryUser:
    id: UUID
    username: str
    display_name: str
    #: Opcional desde la 0058. Solo la ficha lo publica, la lista no.
    email: str | None
    role: Role
    is_disabled: bool
    created_at: datetime
    last_seen_at: datetime | None
    avatar_version: str | None


@dataclass(frozen=True, slots=True)
class DirectoryUserDetail:
    user: DirectoryUser
    revoked_permissions: frozenset[Permission]


def _user_of(row: object) -> DirectoryUser:
    return DirectoryUser(
        id=row["id"],  # type: ignore[index]
        username=row["username"],  # type: ignore[index]
        display_name=row["display_name"],  # type: ignore[index]
        email=row["email"],  # type: ignore[index]
        role=Role(row["role"]),  # type: ignore[index]
        is_disabled=row["status"] == "disabled",  # type: ignore[index]
        created_at=row["created_at"],  # type: ignore[index]
        last_seen_at=row["last_seen_at"],  # type: ignore[index]
        avatar_version=None
        if row["avatar_file_key"] is None  # type: ignore[index]
        else avatar_version_of(row["avatar_file_key"]),  # type: ignore[index]
    )


class UserDirectory:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_users(self) -> list[DirectoryUser]:
        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(_SELECT_USERS_SQL)).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la lista de usuarios: la base de datos no respondió."
            ) from exc
        return [_user_of(row) for row in rows]

    async def get_user(self, user_id: UUID) -> DirectoryUserDetail | None:
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_USER_SQL, {"user_id": user_id})
                ).mappings().first()
                if row is None:
                    return None
                revoked_rows = (
                    await connection.execute(_SELECT_REVOKED_SQL, {"user_id": user_id})
                ).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el usuario: la base de datos no respondió."
            ) from exc
        # Una fila con un permiso fuera del catálogo es obsoleta: se ignora,
        # igual que en `PermissionStore`.
        revoked = frozenset(
            Permission(r["permission"])
            for r in revoked_rows
            if r["permission"] in CATALOGUE_VALUES
        )
        return DirectoryUserDetail(user=_user_of(row), revoked_permissions=revoked)
