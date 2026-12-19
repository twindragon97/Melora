"""La cuenta borrada a mitad de una escritura de mixes o recomendaciones.

El worker no puede bloquear `app_user`: lee sin cerrojo que el usuario exista y deja la carrera con el borrado a la
clave foránea del `INSERT`, que falla si la cuenta desapareció entre la lectura y la escritura. Ese fallo, y sólo ése,
equivale a «no publicado»; la transacción se deshace entera porque la excepción sale de ella.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from sqlalchemy.exc import IntegrityError

from melora.platform.errors import PersonalizationLockTimeoutError

FOREIGN_KEY_VIOLATION_SQLSTATE = "23503"
# Nombre por defecto de Postgres para la clave foránea `user_id -> app_user`; otra clave foránea (una pista que
# no existe) no es una cuenta borrada y debe seguir subiendo.
_ACCOUNT_CONSTRAINT_SUFFIX = "_user_id_fkey"

_Result = TypeVar("_Result")


def is_account_gone(exc: IntegrityError) -> bool:
    driver_error = exc.orig
    if driver_error is None:
        return False
    cause = getattr(driver_error, "__cause__", None)
    sqlstate = getattr(driver_error, "sqlstate", None) or getattr(cause, "sqlstate", None)
    constraint = getattr(driver_error, "constraint_name", None) or getattr(cause, "constraint_name", None)
    return sqlstate == FOREIGN_KEY_VIOLATION_SQLSTATE and str(constraint or "").endswith(_ACCOUNT_CONSTRAINT_SUFFIX)


def when_account_gone(
    result: _Result,
) -> Callable[[Callable[..., Awaitable[_Result]]], Callable[..., Awaitable[_Result]]]:
    """Decora un método asíncrono: si la cuenta desapareció durante su escritura o venció un cerrojo del usuario,
    devuelve `result` («no publicado»)."""

    def decorate(method: Callable[..., Awaitable[_Result]]) -> Callable[..., Awaitable[_Result]]:
        @functools.wraps(method)
        async def wrapper(*args: Any, **kwargs: Any) -> _Result:
            try:
                return await method(*args, **kwargs)
            except IntegrityError as exc:
                if not is_account_gone(exc):
                    raise
                return result
            except PersonalizationLockTimeoutError:
                # Una purga o un borrado tiene el cerrojo del usuario: no se publica y el turno siguiente lo reintenta.
                return result

        return wrapper

    return decorate
