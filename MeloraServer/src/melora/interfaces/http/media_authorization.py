"""Autorización de la ruta de bytes de audio: MediaTicket **o** `Authorization: Bearer`.

ADR-0006 §9.7: los dos son equivalentes. Un reproductor nativo no puede poner
cabeceras de forma fiable, así que lleva el ticket en la URL; un cliente que sí
puede no necesita tickets.

Por eso esta ruta **no puede** depender de `require_session` (que rechaza la
petición sin cabecera): AT-6 (`session_enforcement.py`) acepta esta dependencia
como equivalente, identificándola por identidad igual que a `require_session`,
y solo si la ruta declara `MEDIA_TICKET` (`capability.py`).

Si llegan los dos, manda el ticket: un cliente cuyo cliente HTTP añade siempre
un access token caducado no debe perder la reproducción teniendo un ticket
bueno. Con ticket, la sesión se comprueba contra `session` en cada petición
(`MediaSessionLiveness`); con Bearer, `require_session` ya lo hace y además se
exige `playback.use`, que es lo que exigió la emisión del ticket.

El `asset_id` que se autoriza es el que de verdad lleva el camino de la
petición: se lee de `request.path_params`, nunca de un parámetro propio de
esta función (auditoría de seguridad M17, H1; ADR-0008 §5.2).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from fastapi import BackgroundTasks, Header, HTTPException, Query, Request

from melora.identity.permissions import Permission
from melora.interfaces.http.authentication import (
    SessionAuthenticationError,
    SessionValidationUnavailableError,
    require_session,
)
from melora.interfaces.http.authorization import require_permission
from melora.media.artwork_ticket_authorizer import ArtworkTicketAuthorizer
from melora.media.artwork_profiles import ARTWORK_PROFILE_NAMES
from melora.media.audio_ticket_authorizer import AudioTicketAuthorizer
from melora.media.profiles import DEFAULT_PLAYBACK_PROFILE
from melora.media.ticket import RESOURCE_ID_MISMATCH, MediaTicketRejected
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError

#: Las comprobaciones de permiso de `authorization.py` son dependencias de
#: FastAPI que reciben la sesión; aquí se llama a la guarda a mano, con la sesión
#: ya validada, porque la resolución de `Depends` no admite "esta o aquella".
_require_playback_use = require_permission(Permission.PLAYBACK_USE)


async def authorize_audio_request(
    request: Request,
    background_tasks: BackgroundTasks,
    prf: str = Query(default=DEFAULT_PLAYBACK_PROFILE),
    ticket: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Deja pasar la petición o levanta el `401`/`503` que corresponda.

    El código del `401` es el del ticket (`media_ticket.*`) o el de
    `require_session` (`auth.*`), de modo que el cliente sabe si debe refrescar
    la referencia o la sesión. Nunca se registra el ticket.
    """
    # `ticket is None` no basta: `?ticket=` (vacío) llega como `""`, no como
    # `None`, y una cadena vacía nunca es un ticket válido. Tratarla como
    # presente desactivaría el camino por `Authorization: Bearer` que
    # ADR-0006 §9.7 promete como alternativa equivalente (auditoría de
    # seguridad M17, H5): una petición con `?ticket=` vacío y un `Bearer`
    # válido debe servirse por cabecera, no rechazarse con el motivo del
    # ticket.
    if not ticket:
        session = await require_session(request, background_tasks, authorization)
        await _require_playback_use(request, session)
        return

    # El identificador del recurso se lee de `request.path_params`, no se
    # declara como parámetro propio: si se declarara `asset_id: str` aquí,
    # FastAPI lo resolvería por *nombre*, y en una ruta que llamara distinto a
    # su parámetro de camino (la actual es `/api/v1/media/audio/{asset_id}`,
    # pero una futura no tiene por qué coincidir) pasaría a resolverse como
    # parámetro de *query* -- un valor que elige quien llama, no el camino que
    # de verdad sirve el manejador (ADR-0008 §5.2). Un nombre distinto falla
    # cerrado aquí en vez de abrirse a la query.
    asset_id = request.path_params.get("asset_id")
    if asset_id is None:
        raise SessionAuthenticationError(RESOURCE_ID_MISMATCH)

    authorizer: AudioTicketAuthorizer = request.app.state.audio_ticket_authorizer
    try:
        verdict = await authorizer.authorize(ticket, asset_id=asset_id, profile=prf)
    except (DatabaseUnavailableError, ConfigurationError) as exc:
        raise SessionValidationUnavailableError from exc
    if isinstance(verdict, MediaTicketRejected):
        raise SessionAuthenticationError(verdict.code)


@dataclass(frozen=True, slots=True)
class ArtworkPrincipal:
    """Quién pide los bytes de una carátula; lo deja la guarda en `request.state`.

    `ticket_expires_at` es `None` con `Authorization: Bearer`: sin ticket no hay
    vida que acotar en `Cache-Control`.
    """

    user_id: UUID
    session_id: UUID
    ticket_expires_at: datetime | None


def validate_artwork_path(request: Request) -> None:
    """`404` si el perfil no es de la escalera o el id no es un UUID (M27 §1.7, Aud-C8).

    Va **antes** que la guarda de autorización en las dependencias de la ruta: no lee
    el ticket ni toca disco ni base de datos, así que una petición con un perfil
    inventado no distingue un ticket válido de uno que no lo es.
    """
    profile = request.path_params.get("profile")
    artwork_id = request.path_params.get("artwork_id")
    if profile not in ARTWORK_PROFILE_NAMES:
        raise HTTPException(status_code=404)
    try:
        UUID(str(artwork_id))
    except ValueError:
        raise HTTPException(status_code=404) from None


async def authorize_artwork_request(
    request: Request,
    background_tasks: BackgroundTasks,
    ticket: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Como `authorize_audio_request`, para carátulas (M27 §1.8).

    Exige sesión viva, **no** `playback.use`. `artwork_id` y `profile` se leen
    de `request.path_params` por la misma razón que `asset_id` arriba: no
    pueden venir de la query. Con ticket la sesión se comprueba en cada
    petición (Aud-C7); sin él, `require_session` ya lo hace. Deja el
    `ArtworkPrincipal` en `request.state.artwork_principal`.
    """
    if not ticket:
        session = await require_session(request, background_tasks, authorization)
        request.state.artwork_principal = ArtworkPrincipal(
            user_id=session.user_id, session_id=session.session_id, ticket_expires_at=None
        )
        return

    artwork_id = request.path_params.get("artwork_id")
    profile = request.path_params.get("profile")
    if artwork_id is None or profile is None:
        raise SessionAuthenticationError(RESOURCE_ID_MISMATCH)

    authorizer: ArtworkTicketAuthorizer = request.app.state.artwork_ticket_authorizer
    try:
        verdict = await authorizer.authorize(ticket, artwork_id=artwork_id, profile=profile)
    except (DatabaseUnavailableError, ConfigurationError) as exc:
        raise SessionValidationUnavailableError from exc
    if isinstance(verdict, MediaTicketRejected):
        raise SessionAuthenticationError(verdict.code)
    request.state.artwork_principal = ArtworkPrincipal(
        user_id=verdict.user_id,
        session_id=verdict.session_id,
        ticket_expires_at=verdict.expires_at,
    )
