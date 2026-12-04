"""Clasifica un fallo de conexión a PostgreSQL al arrancar.

Un servidor que no responde se arregla esperando; una contraseña rechazada o una base que no
existe, no. Se distingue por el SQLSTATE que el servidor devuelve (el texto del mensaje depende
del idioma del servidor), que SQLAlchemy deja en `orig.sqlstate` con el controlador asyncpg.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import NoReturn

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


#: SQLSTATE de «el servidor se apaga, arranca o no admite más conexiones»: se arregla esperando.
_UNAVAILABLE_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300"})
_CONNECTION_EXCEPTION_CLASS = "08"
#: Clase «data exception» y `raise_exception`: su mensaje suele incluir el valor que se rechazó.
_MESSAGE_WITHHELD_CLASSES = frozenset({"22"})
_MESSAGE_WITHHELD_SQLSTATES = frozenset({"P0001"})


def _error_with_sqlstate(error: BaseException) -> BaseException | None:
    """La excepción de la cadena (o su `orig`) que lleva el SQLSTATE, sin mirar ningún texto."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for candidate in (current, getattr(current, "orig", None)):
            if isinstance(getattr(candidate, "sqlstate", None), str):
                return candidate
        # Un `raise ... from None` dice que lo anterior no es la causa: no se le atribuye el fallo.
        implicit_context = None if current.__suppress_context__ else current.__context__
        current = current.__cause__ or implicit_context
    return None


def _sqlstate_of(error: BaseException) -> str | None:
    carrier = _error_with_sqlstate(error)
    return None if carrier is None else carrier.sqlstate  # type: ignore[attr-defined,no-any-return]


def describe_postgres_failure(error: BaseException) -> str | None:
    """Clase, SQLSTATE y mensaje principal de un error de PostgreSQL; `None` si no lo es.

    No usa `str(error)`: el controlador le añade `DETAIL`, que puede llevar valores de fila. Los
    errores de datos (clase 22) y los lanzados por una función (`P0001`) pueden llevar en el propio
    mensaje el valor de entrada, así que de ésos sólo se registra la clase y el SQLSTATE.
    """
    carrier = _error_with_sqlstate(error)
    if carrier is None:
        return None
    sqlstate: str = carrier.sqlstate  # type: ignore[attr-defined]
    prefix = f"clase {sqlstate[:2]}, SQLSTATE {sqlstate}"
    if sqlstate[:2] in _MESSAGE_WITHHELD_CLASSES or sqlstate in _MESSAGE_WITHHELD_SQLSTATES:
        return prefix
    first_arg = carrier.args[0] if carrier.args else ""
    main_message = str(first_arg).splitlines()[0] if str(first_arg) else type(carrier).__name__
    return f"{prefix}: {main_message}"


def log_unexpected_startup_failure(
    logger: logging.Logger, error: BaseException, *, phase: str, outcome: str
) -> None:
    """Registra un fallo inesperado de arranque sin traceback ni `DETAIL` si es de PostgreSQL."""
    postgres_failure = describe_postgres_failure(error)
    if postgres_failure is None:
        logger.error("Fallo inesperado en %s; %s", phase, outcome, exc_info=error)
    else:
        # Sin traceback ni `str(error)`: el DETAIL de PostgreSQL puede llevar valores de fila.
        logger.error("Fallo de PostgreSQL en %s (%s); %s", phase, postgres_failure, outcome)


def _describe_unavailable(error: Exception) -> str:
    """Texto de «no disponible» sin el `[SQL: ...]` ni los parámetros que `SQLAlchemyError` añade."""
    postgres_failure = describe_postgres_failure(error)
    if postgres_failure is not None:
        return postgres_failure
    if isinstance(error, SQLAlchemyError):
        lines = str(error).splitlines()
        return f"{type(error).__name__}: {lines[0] if lines else ''}"
    return str(error)


def _is_connection_level(sqlstate: str | None) -> bool:
    """Sin SQLSTATE (socket, timeout) o con uno de conexión/disponibilidad; cualquier otro es un error de SQL."""
    if sqlstate is None:
        return True
    return sqlstate.startswith(_CONNECTION_EXCEPTION_CLASS) or sqlstate in _UNAVAILABLE_SQLSTATES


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
) -> DatabaseUnavailableError | DatabaseRejectedError | None:
    """Convierte un fallo de conexión en el error que decide si se reintenta.

    `roles` son los roles que la fase protegida puede haber usado: si el servidor rechaza una
    credencial sin decir cuál, el mensaje nombra todos los candidatos. Devuelve `None` si el fallo
    es un error de SQL (columna inexistente, clave duplicada...) que no tiene que ver con la conexión.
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
    if not _is_connection_level(sqlstate):
        return None
    return DatabaseUnavailableError(_describe_unavailable(error))


def raise_classified_connection_failure(
    error: Exception,
    *,
    roles: tuple[RoleCredential, ...],
    database_name: str,
) -> NoReturn:
    """Lanza el fallo clasificado; si no es de conexión, relanza el original para que sea un fallo inesperado."""
    classified = classify_connection_failure(error, roles=roles, database_name=database_name)
    if classified is None:
        raise error
    raise classified from error
