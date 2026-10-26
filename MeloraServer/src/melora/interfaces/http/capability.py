"""Declaración obligatoria de lo que exige cada ruta (D-05, ADR-0010 §1.5 AT-4).

FastAPI resuelve la autorización con `Depends`, y eso es solo una convención:
nada impide escribir una ruta y olvidar la dependencia (ADR-0010 §1.2). Este
módulo da a cada ruta un sitio único y obligatorio donde declararlo, de forma
que `capability_audit.py` (AT-4) pueda recorrer el registro de rutas ya
construido y detectar la que falte.

La declaración vive en `openapi_extra` porque es el único punto de extensión
de FastAPI que sobrevive intacto hasta el objeto `APIRoute` en `app.routes`,
que es lo que AT-4 recorre en tiempo de ejecución.

### Qué cambió en M5, y por qué era urgente

Hasta M4, las rutas declaraban cadenas inventadas para esto: `session.list`,
`session.logout`, `session.revoke_one`, `session.revoke_scope`. **Ninguna
existe en el catálogo congelado de ADR-0006 §1**, que además prohíbe
explícitamente una taxonomía paralela. Mientras nadie autorizaba con ellas no
hacían daño; en cuanto los permisos pasan a ser reales, tener dos vocabularios
obliga a una tabla de traducción entre ellos, y una tabla de traducción de
permisos es donde se cuelan los fallos de autorización. Con cuatro rutas el
cambio costaba una tarde.

Ahora hay exactamente tres formas de declarar, y **las dos declaran y exigen a
la vez**:

- `requires_permission(Permission.X)` — declara `X` **y** añade la
  dependencia que comprueba `X`. Salen de la misma llamada, así que no se
  pueden desincronizar.
- `requires_recent_reauth(Permission.X)` — lo mismo que la anterior y, además,
  exige una contraseña introducida hace 5 minutos o menos (ADR-0006 §8). Es la
  forma de toda operación crítica; ver `recent_reauth.py` para la escalera.
- `requires_session_only()` — basta con estar autenticado. Es el caso de la
  autogestión de sesiones y de `/me/bootstrap`: gestionar **lo tuyo** no es
  ninguno de los 25 permisos del catálogo, y no debe serlo.

`requires_session_only()` es un valor explícito y no la ausencia de
declaración, porque la ausencia es indistinguible del olvido -- que es
exactamente lo que AT-4 existe para cazar.

No cubre WebSockets: `APIWebSocketRoute` no tiene `openapi_extra` y
`@router.websocket(...)` no acepta ese kwarg (verificado sobre FastAPI
0.141.1). Mientras no exista ese canal, `capability_audit.py` trata todo
WebSocket como violación incondicional -- fallar cerrado -- en vez de dejarlo
pasar sin declaración posible.
"""

from __future__ import annotations

from fastapi import Depends

from melora.identity.permissions import Permission
from melora.interfaces.http.authorization import require_permission
from melora.interfaces.http.media_authorization import (
    authorize_artwork_request,
    authorize_audio_request,
    validate_artwork_path,
)
from melora.interfaces.http.recent_reauth import require_recent_reauth

CAPABILITY_MARKER = "x-melora-capability"

#: Valor declarado por las rutas que solo exigen una sesión válida. No es un
#: identificador de permiso y nunca puede serlo: lleva un guion, que el
#: criterio de nomenclatura de D-77 prohíbe en los permisos (el separador es
#: el punto). Confundirlos es imposible por construcción.
SESSION_ONLY = "session-only"

#: Valor declarado por la ruta de bytes de audio, que se autoriza con un
#: MediaTicket **o** con `Authorization: Bearer` (ADR-0006 §9.7). Lleva guion
#: por la misma razón que `SESSION_ONLY`: no puede confundirse con un permiso.
MEDIA_TICKET = "media-ticket"

#: Igual para la ruta de bytes de carátula (M27 §1.8): ticket **o** Bearer, sin
#: `playback.use`. Declaración distinta de `MEDIA_TICKET` para que AT-6 empareje
#: cada ruta con **su** guarda y no con cualquiera del conjunto.
ARTWORK_TICKET = "artwork-ticket"


def requires_session_only() -> dict[str, object]:
    """Kwargs para una ruta que solo exige estar autenticado.

    Uso: `@router.get("/api/v1/me/bootstrap", **requires_session_only())`.

    La sesión la sigue exigiendo `require_session` como dependencia propia de
    la ruta (AT-6): esto declara *por qué* no hace falta nada más.
    """
    return {"openapi_extra": {CAPABILITY_MARKER: SESSION_ONLY}}


def requires_permission(permission: Permission) -> dict[str, object]:
    """Kwargs que declaran **y exigen** `permission`.

    Uso: `@router.get("/api/v1/algo", **requires_permission(Permission.USERS_READ))`.

    Devuelve la declaración y la dependencia juntas a propósito. Separarlas
    -- declarar por un lado y comprobar por otro -- permite que una ruta diga
    que exige `users.read` y compruebe otra cosa, o nada. AT-7 lo verifica
    igualmente, porque una convención sin comprobación acaba rota; pero que la
    forma normal de escribirlo sea también la correcta es la primera defensa.
    """
    return {
        "openapi_extra": {CAPABILITY_MARKER: permission.value},
        "dependencies": [Depends(require_permission(permission))],
    }


def requires_recent_reauth(permission: Permission) -> dict[str, object]:
    """Kwargs de una operación crítica: `permission` **y** reautenticación reciente.

    El permiso va primero en `dependencies` y FastAPI las resuelve en ese orden,
    así que quien no tiene el permiso recibe `403 auth.permission_denied` y no
    `auth.reauth_required` (`recent_reauth.py` explica por qué ese orden).
    Reutiliza `requires_permission` para que AT-7 siga viendo la guarda del
    permiso como dependencia directa de la ruta.
    """
    declaration = requires_permission(permission)
    guards = list(declaration["dependencies"])  # type: ignore[call-overload]
    guards.append(Depends(require_recent_reauth))
    return {**declaration, "dependencies": guards}


def requires_media_ticket_or_session() -> dict[str, object]:
    """Kwargs de la ruta de bytes de audio: declara `MEDIA_TICKET` y exige la guarda.

    No usa `require_session` porque un reproductor nativo no manda cabeceras;
    AT-6 acepta `authorize_audio_request` en su lugar solo para rutas que
    declaran `MEDIA_TICKET`. Ver `media_authorization.py`.
    """
    return {
        "openapi_extra": {CAPABILITY_MARKER: MEDIA_TICKET},
        "dependencies": [Depends(authorize_audio_request)],
    }


def requires_artwork_ticket_or_session() -> dict[str, object]:
    """Kwargs de la ruta de bytes de carátula: declara `ARTWORK_TICKET` y exige su guarda."""
    return {
        "openapi_extra": {CAPABILITY_MARKER: ARTWORK_TICKET},
        "dependencies": [Depends(validate_artwork_path), Depends(authorize_artwork_request)],
    }
