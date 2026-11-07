"""Los datos de identidad que `/me/bootstrap` devuelve (M5 §4.1).

Aparte de `permission_store.py` porque son dos preguntas distintas -- "quién
eres" y "qué puedes hacer" -- y solo una de las dos la necesita la guarda de
permisos en cada petición autenticada. Juntarlas obligaría a leer el perfil
entero cada vez que se comprueba un permiso.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permission_store import UnknownUserError
from melora.identity.permissions import Role
from melora.platform.errors import DatabaseUnavailableError

_SELECT_PROFILE_SQL = text(
    "SELECT id, username, display_name, email, role, created_at "
    "FROM app_user WHERE id = :user_id"
)


@dataclass(frozen=True, slots=True)
class UserProfile:
    """Identidad visible del usuario autenticado.

    Sin `status`: si la cuenta no estuviera activa, la validación de sesión ya
    habría rechazado la petición (M4 §3.2). Devolverlo aquí sería publicar un
    campo que siempre vale lo mismo.
    """

    id: UUID
    username: str
    display_name: str
    #: `None` desde la 0058: el correo es opcional.
    email: str | None
    role: Role
    #: Cuándo se creó la cuenta. Lo pinta la pantalla de perfil ("member
    #: since"), y **se añade porque el dato existe**: sin él, el cliente
    #: tenía que tomar la fecha del usuario de demostración, así que a una
    #: cuenta nueva le enseñaba la fecha de otra. Un hueco es honesto; un
    #: dato de otra persona, no.
    created_at: datetime


class ProfileReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def load(self, user_id: UUID) -> UserProfile:
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(
                        _SELECT_PROFILE_SQL, {"user_id": user_id}
                    )
                ).mappings().first()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el perfil: la base de datos no respondió."
            ) from exc

        if row is None:
            raise UnknownUserError(str(user_id))

        return UserProfile(
            id=row["id"],
            username=row["username"],
            display_name=row["display_name"],
            email=row["email"],
            role=Role(row["role"]),
            created_at=row["created_at"],
        )
