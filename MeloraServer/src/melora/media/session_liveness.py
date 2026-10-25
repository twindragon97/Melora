"""¿Sigue viva la sesión a la que está ligado un ticket? (ADR-0006 §9.2).

Distinto de `identity/session_validation.py:SessionValidator`: aquel valida un
access token y busca por su hash; el ticket no lleva access token, lleva un
`session_id`. "Viva" es la misma condición única de todo el servidor
(M4 §2.1): sin `revoked_at`, sin haber llegado a `expires_at`, y con la cuenta
`active`. Cerrar sesión o desactivar al usuario corta así la reproducción.

Además, el usuario debe conservar `playback.use` (D-121, ADR-0006 §9 regla 13).
El permiso se mira al emitir el ticket, pero el ticket vive hasta 6 h: sin
esta comprobación, retirar el permiso no cortaba nada mientras que cerrar
sesión sí, y esa asimetría no tiene motivo. La autoridad sobre qué permisos
tiene alguien sigue siendo `resolve_permissions`; aquí solo se le dan el rol y
las concesiones leídos en la misma consulta que la sesión, sin repetir en SQL
el mapeo rol -> permisos.

Se consulta la base en cada petición, sin caché: la garantía de ADR-0006 §9.2
es "menos de un segundo", y una caché con TTL la rompería.

El `sub` del ticket se compara con el dueño de la sesión: un ticket cuyo
`sid` es de otro usuario no es de nadie. El resultado es el mismo
`SESSION_NOT_ALIVE`, para que no se distinga "no existe" de "no es tuya".
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permissions import (
    CATALOGUE_VALUES,
    Permission,
    PermissionGrant,
    Role,
    resolve_permissions,
)
from melora.media.ticket import (
    SESSION_NOT_ALIVE,
    MediaTicketClaims,
    MediaTicketRejected,
    MediaTicketVerification,
)
from melora.platform.errors import DatabaseUnavailableError

# El `LEFT JOIN` devuelve una fila por concesión del usuario (o una sola, con
# `permission` nulo, si no tiene ninguna): los campos de sesión se repiten en
# todas. No se filtra por `playback.use`; se traen todas y las decide
# `resolve_permissions`, que es para lo que está diseñada.
SELECT_SESSION_LIVENESS_SQL = text(
    "SELECT s.user_id, s.revoked_at, s.expires_at, u.status, u.role, "
    "g.permission, g.granted "
    "FROM session s JOIN app_user u ON u.id = s.user_id "
    "LEFT JOIN user_permission_grant g ON g.user_id = u.id "
    "WHERE s.id = :session_id"
)


class MediaSessionLiveness:
    """Comprueba contra `session` que el `sid` de un ticket sigue activo.

    Una instancia por proceso `api`, con su propio motor (mismo patrón que
    `SessionValidator`).
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def require_alive(self, claims: MediaTicketClaims) -> MediaTicketVerification:
        """Devuelve los mismos `claims` si la sesión vive y puede reproducir.

        Sin sesión viva, o sin `playback.use` efectivo, el rechazo es el mismo
        `SESSION_NOT_ALIVE`: para quien reproduce, perder el permiso corta igual
        que cerrar sesión, y no hace falta un código que lo distinga.

        Una base que no responde levanta `DatabaseUnavailableError`, no un
        rechazo: no saber no es lo mismo que "la sesión murió", y el
        cliente no debe tirar su sesión por un fallo del servidor.
        """
        return await self._check(claims, requires_playback_use=True)

    async def require_session_alive(self, claims: MediaTicketClaims) -> MediaTicketVerification:
        """Como `require_alive`, pero sin exigir `playback.use`.

        Para los tickets de carátula (M27 §1.8): ver una portada no es
        reproducir, y quitar `playback.use` no debe dejar la interfaz sin
        imágenes. Sesión revocada, caducada, de otro usuario o cuenta no activa
        se rechazan igual.
        """
        return await self._check(claims, requires_playback_use=False)

    async def _check(
        self, claims: MediaTicketClaims, *, requires_playback_use: bool
    ) -> MediaTicketVerification:
        try:
            async with self._engine.connect() as connection:
                rows = (
                    await connection.execute(
                        SELECT_SESSION_LIVENESS_SQL, {"session_id": claims.session_id}
                    )
                ).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar la sesión del ticket: la base de datos no respondió."
            ) from exc

        if not rows:
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        row = rows[0]
        if row["user_id"] != claims.user_id:
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        if row["revoked_at"] is not None or self._now() >= row["expires_at"]:
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        if row["status"] != "active":
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        if requires_playback_use and Permission.PLAYBACK_USE not in effective_permissions(rows):
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        return claims


def effective_permissions(rows: Sequence[Mapping[str, object]]) -> frozenset[Permission]:
    """Permisos efectivos del dueño de la sesión, vía `resolve_permissions`."""
    grants = [
        PermissionGrant(permission=Permission(row["permission"]), granted=bool(row["granted"]))
        for row in rows
        # Misma política que `PermissionStore.load`: una fila de un permiso que
        # el catálogo no conoce es obsoleta y se ignora, no se interpreta.
        if row["permission"] in CATALOGUE_VALUES
    ]
    return resolve_permissions(Role(rows[0]["role"]), grants)
