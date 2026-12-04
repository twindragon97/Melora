"""Clasifica un fallo de conexión a PostgreSQL al arrancar.

Un servidor que no responde se arregla esperando; una contraseña rechazada o una base que no
existe, no. Se distingue por el SQLSTATE que el servidor devuelve (el texto del mensaje depende
del idioma del servidor), que SQLAlchemy deja en `orig.sqlstate` con el controlador asyncpg.
"""

from __future__ import annotations

from dataclasses import dataclass

import asyncpg
from sqlalchemy.exc import SQLAlchemyError

from melora.platform.errors import DatabaseRejectedError, DatabaseUnavailableError

#: Fallos que un paso de arranque contra la base puede soltar y que se clasifican. Incluye el error
#: crudo de asyncpg porque el motor propio de Alembic no lo envuelve en `SQLAlchemyError`.
DATABASE_STARTUP_ERRORS = (OSError, SQLAlchemyError, asyncpg.PostgresError)

SQLSTATE_INVALID_AUTHORIZATION = "28000"
SQLSTATE_INVALID_PASSWORD = "28P01"
SQLSTATE_INVALID_CATALOG_NAME = "3D000"

DATABASE_NAME_ENV = "MELORA_DB_NAME"

#: Salida de un proceso cuando PostgreSQL rechazó la credencial o la base no existe: reintentar no lo arregla.
DATABASE_REJECTED_EXIT_CODE = 5


@dataclass(frozen=True)
class RoleCredential:
    """Un rol de PostgreSQL y las variables de entorno donde viven su nombre y su contraseña."""

    user: str
    user_env: str
    password_env: str


def _sqlstate_of(error: BaseException) -> str | None:
    """SQLSTATE de la excepción o de la que la causó, sin mirar ningún texto."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for candidate in (current, getattr(current, "orig", None)):
            sqlstate = getattr(candidate, "sqlstate", None)
            if isinstance(sqlstate, str):
                return sqlstate
        current = current.__cause__ or current.__context__
    return None


def _describe_roles(roles: tuple[RoleCredential, ...]) -> str:
    quoted = [f"«{role.user}»" for role in roles]
    if len(quoted) == 1:
        return f"el rol {quoted[0]}"
    return f"alguno de los roles {', '.join(quoted[:-1])} o {quoted[-1]}"


def classify_connection_failure(
    error: Exception,
    *,
    roles: tuple[RoleCredential, ...],
    database_name: str,
) -> DatabaseUnavailableError | DatabaseRejectedError:
    """Convierte un fallo de conexión en el error que decide si se reintenta.

    `roles` son los roles que la fase protegida puede haber usado: si el servidor rechaza una
    credencial sin decir cuál, el mensaje nombra todos los candidatos.
    """
    sqlstate = _sqlstate_of(error)
    if sqlstate == SQLSTATE_INVALID_PASSWORD:
        # PostgreSQL devuelve este mismo código para un rol que no existe, así que se pide revisar ambos datos.
        to_review = "; ".join(
            f"revisa el usuario ({role.user_env}) y su contraseña ({role.password_env})" for role in roles
        )
        return DatabaseRejectedError(
            f"PostgreSQL rechazó la autenticación al conectar con {_describe_roles(roles)}: {to_review}. "
            "Reintentar no lo arregla."
        )
    if sqlstate == SQLSTATE_INVALID_AUTHORIZATION:
        return DatabaseRejectedError(
            f"PostgreSQL no autoriza conectar con {_describe_roles(roles)} desde este equipo "
            "(falta una entrada en pg_hba.conf o el rol no tiene permiso LOGIN). "
            "Reintentar no lo arregla."
        )
    if sqlstate == SQLSTATE_INVALID_CATALOG_NAME:
        return DatabaseRejectedError(
            f"La base de datos «{database_name}» no existe en PostgreSQL. "
            f"Revisa la variable {DATABASE_NAME_ENV}; reintentar no lo arregla."
        )
    return DatabaseUnavailableError(str(error))
