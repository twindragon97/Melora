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
"""

from __future__ import annotations

from fastapi import BackgroundTasks, Header, Query, Request

from melora.identity.permissions import Permission
from melora.interfaces.http.authentication import (
    SessionAuthenticationError,
    SessionValidationUnavailableError,
    require_session,
)
from melora.interfaces.http.authorization import require_permission
from melora.media.audio_ticket_authorizer import AudioTicketAuthorizer
from melora.media.profiles import DEFAULT_PLAYBACK_PROFILE
from melora.media.ticket import MediaTicketRejected
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError

#: Las comprobaciones de permiso de `authorization.py` son dependencias de
#: FastAPI que reciben la sesión; aquí se llama a la guarda a mano, con la sesión
#: ya validada, porque la resolución de `Depends` no admite "esta o aquella".
_require_playback_use = require_permission(Permission.PLAYBACK_USE)


async def authorize_audio_request(
    request: Request,
    background_tasks: BackgroundTasks,
    asset_id: str,
    prf: str = Query(default=DEFAULT_PLAYBACK_PROFILE),
    ticket: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Deja pasar la petición o levanta el `401`/`503` que corresponda.

    El código del `401` es el del ticket (`media_ticket.*`) o el de
    `require_session` (`auth.*`), de modo que el cliente sabe si debe refrescar
    la referencia o la sesión. Nunca se registra el ticket.
    """
    if ticket is None:
        session = await require_session(request, background_tasks, authorization)
        await _require_playback_use(request, session)
        return

    authorizer: AudioTicketAuthorizer = request.app.state.audio_ticket_authorizer
    try:
        verdict = await authorizer.authorize(ticket, asset_id=asset_id, profile=prf)
    except (DatabaseUnavailableError, ConfigurationError) as exc:
        raise SessionValidationUnavailableError from exc
    if isinstance(verdict, MediaTicketRejected):
        raise SessionAuthenticationError(verdict.code)
