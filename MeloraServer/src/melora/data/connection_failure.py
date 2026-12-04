"""Clasifica un fallo de conexión a PostgreSQL al arrancar.

Un servidor que no responde se arregla esperando; una contraseña rechazada o una base que no
existe, no. Se distingue por el SQLSTATE que el servidor devuelve (el texto del mensaje depende
del idioma del servidor), que SQLAlchemy deja en `orig.sqlstate` con el controlador asyncpg.
"""

from __future__ import annotations

from dataclasses import dataclass

from melora.platform.errors import DatabaseRejectedError, DatabaseUnavailableError

SQLSTATE_INVALID_AUTHORIZATION = "28000"
SQLSTATE_INVALID_PASSWORD = "28P01"
SQLSTATE_INVALID_CATALOG_NAME = "3D000"
_CREDENTIAL_SQLSTATES = frozenset({SQLSTATE_INVALID_AUTHORIZATION, SQLSTATE_INVALID_PASSWORD})

DATABASE_NAME_ENV = "MELORA_DB_NAME"


@dataclass(frozen=True)
class RoleCredential:
    """Un rol de PostgreSQL y la variable de entorno donde vive su contraseña."""

    user: str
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
    if sqlstate in _CREDENTIAL_SQLSTATES:
        described = ", ".join(f"«{role.user}» (variable {role.password_env})" for role in roles)
        return DatabaseRejectedError(
            f"PostgreSQL rechazó la autenticación del rol {described}. "
            "Revisa la contraseña de ese rol; reintentar no lo arregla."
        )
    if sqlstate == SQLSTATE_INVALID_CATALOG_NAME:
        return DatabaseRejectedError(
            f"La base de datos «{database_name}» no existe en PostgreSQL. "
            f"Revisa la variable {DATABASE_NAME_ENV}; reintentar no lo arregla."
        )
    return DatabaseUnavailableError(str(error))
