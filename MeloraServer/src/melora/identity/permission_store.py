"""Lectura de los permisos efectivos de un usuario (M5 §3).

Separado de `identity/permissions.py` a propósito: allí vive el modelo —el
catálogo congelado, los paquetes de rol, la resolución y las reglas de
objetivo— y no sabe que existe una base de datos. Eso es lo que permite
probarlo entero sin PostgreSQL. Aquí está lo único que necesita la base: leer
las excepciones de un usuario y su `permissions_version`.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.identity.permissions import (
    CATALOGUE_VALUES,
    Permission,
    PermissionGrant,
    Role,
    resolve_permissions,
)
from melora.platform.errors import DatabaseUnavailableError

# Una sola consulta para las dos cosas. El `LEFT JOIN` hace que un usuario
# sin ninguna excepción -- el caso normal -- siga devolviendo una fila con su
# versión, en vez de ninguna: distinguir "no tiene excepciones" de "no
# existe" importa, porque lo segundo no debe resolverse a los permisos de su
# rol sino a un error.
_SELECT_PERMISSIONS_SQL = text(
    "SELECT u.permissions_version, g.permission, g.granted "
    "FROM app_user u "
    "LEFT JOIN user_permission_grant g ON g.user_id = u.id "
    "WHERE u.id = :user_id"
)


class UnknownUserError(Exception):
    """Se pidieron los permisos de un usuario que ya no está.

    Ocurre si la cuenta se borra entre la validación de la sesión y esta
    lectura. No es un caso de autorización: es que el sujeto desapareció, y
    resolverlo a "los permisos de su rol" sería inventarse un usuario.
    """


@dataclass(frozen=True, slots=True)
class EffectivePermissions:
    """Lo que `/me/bootstrap` necesita saber sobre lo que puede hacer alguien."""

    permissions: frozenset[Permission]
    version: int


class PermissionStore:
    """Resuelve permisos efectivos leyendo las excepciones de la base."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @staticmethod
    async def _read_rows(connection: AsyncConnection, user_id: UUID) -> list:
        result = await connection.execute(_SELECT_PERMISSIONS_SQL, {"user_id": user_id})
        return list(result.mappings().all())

    async def load(
        self,
        user_id: UUID,
        role: Role,
        *,
        connection: AsyncConnection | None = None,
    ) -> EffectivePermissions:
        """Permisos efectivos de `user_id`, cuyo rol ya validó la sesión.

        El rol llega por parámetro y no se relee: lo trae
        `AuthenticatedSession`, que acaba de leerlo en la misma petición. Una
        segunda lectura no lo haría más fresco -- solo abriría una ventana en
        la que las dos discrepan.

        `connection` es para quien ya tiene una transacción con filas
        bloqueadas: abrir otra conexión del pool desde ahí hace que N
        operaciones concurrentes sobre un pool de N se esperen entre sí hasta
        agotar el tiempo de espera.
        """
        try:
            if connection is not None:
                rows = await self._read_rows(connection, user_id)
            else:
                async with self._engine.connect() as own_connection:
                    rows = await self._read_rows(own_connection, user_id)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudieron leer los permisos: la base de datos no respondió."
            ) from exc

        if not rows:
            raise UnknownUserError(str(user_id))

        grants = [
            PermissionGrant(
                permission=Permission(row["permission"]), granted=row["granted"]
            )
            for row in rows
            if row["permission"] is not None
            # Una excepción que nombra un permiso fuera del catálogo es una
            # fila que quedó de una versión anterior, o un error de quien la
            # escribió. Se **ignora** en vez de reventar: negar el acceso
            # entero de un usuario por una fila obsoleta sería peor que
            # ignorarla, y concederle algo que no sabemos interpretar sería
            # peor todavía. M24a, que será quien las escriba, tendrá que
            # validarlas al escribirlas.
            and row["permission"] in CATALOGUE_VALUES
        ]

        return EffectivePermissions(
            permissions=resolve_permissions(role, grants),
            version=int(rows[0]["permissions_version"]),
        )
