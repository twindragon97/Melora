"""La guarda de reautenticación reciente (ADR-0006 §8): la escalera, escrita una vez.

Una operación crítica exige, **en este orden**:

1. una sesión válida -> `401` con el `code` de `require_session`;
2. el permiso de la ruta -> `403 auth.permission_denied`;
3. una contraseña introducida hace 5 minutos o menos -> `403 auth.reauth_required`.

El orden es deliberado. El permiso va antes que la frescura porque a quien no
puede hacer la operación no hay que invitarle a reautenticarse para nada: la
respuesta `auth.reauth_required` es una promesa de que, tras introducir la
contraseña, la operación seguiría. Y cada peldaño tiene un `code` distinto
porque el cliente reacciona distinto: un `401` manda al login, un
`auth.permission_denied` no tiene arreglo desde el cliente, y
`auth.reauth_required` pide la contraseña **sin cerrar la sesión**.

Por eso es un `403` y no un `401`: un `401` es "esta sesión no vale", y aquí
vale. Y un solo `code` para "nunca reautenticada" y "caducada": el cliente hace
lo mismo con las dos (`POST /auth/reauth` y reintentar), y distinguirlas no le
da nada a quien no sea el dueño de la sesión.

Una ruta crítica **no** monta esto a mano: usa `capability.requires_recent_reauth`,
que lo combina con la declaración del permiso. Así los tres peldaños salen de una
sola llamada y no se pueden reordenar ni olvidar por ruta.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Depends

from melora.identity.reauth import reauth_is_fresh
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session

REAUTH_REQUIRED = "auth.reauth_required"


class RecentReauthRequiredError(Exception):
    """La sesión es válida y tiene el permiso, pero su contraseña no es reciente."""


async def require_recent_reauth(
    session: AuthenticatedSession = Depends(require_session),
) -> AuthenticatedSession:
    """Dependencia que exige `now() - session.reauth_at <= 5 min`, por petición.

    Lee `reauth_at` de la sesión que `require_session` acaba de cargar de la base
    de datos en esta misma petición: ningún valor se cachea entre peticiones.
    """
    if not reauth_is_fresh(session.reauth_at, datetime.now(timezone.utc)):
        raise RecentReauthRequiredError
    return session
