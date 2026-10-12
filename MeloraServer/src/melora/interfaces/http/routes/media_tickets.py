"""`POST /api/v1/media/tickets` (M17 P2, ADR-0011 §7 y §7.1, ADR-0006 §9).

El cliente pide, **al ir a reproducir**, un ticket por cada referencia
explícita que lista. No existe un ticket "para todo" (ADR-0006 §9.1): cada
ticket vale para un asset, un perfil, un usuario y la sesión que lo pidió.

Garantías que esta capa no delega en quien llame:

- El `sub` y el `sid` salen siempre de la sesión autenticada. El cuerpo no
  tiene campo de usuario (`extra="forbid"` lo rechaza si alguien lo manda).
- Se exige `playback.use`, y un asset que no existe o no está `available` no
  recibe ticket: va en `unavailable`, indistinguible entre "no existe" y "no
  disponible".
- El ticket nunca se escribe en un log. La respuesta lleva
  `Cache-Control: no-store`: es una credencial.

Un asset no disponible no hace fallar el lote entero: renovar cincuenta
tickets no debe perderse porque uno de los assets se retiró entretanto.

La URL que se devuelve junto al ticket usa la grafía de ADR-0008 §5.2, con el
prefijo `/api/v1`. El endpoint que sirve esos bytes es otra pieza.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote, urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.media.playable_assets import PlayableAssets
from melora.media.profiles import DEFAULT_PLAYBACK_PROFILE, PLAYBACK_PROFILES
from melora.media.ticket import mint_audio_ticket
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

#: Una cola larga cabe de sobra; más que esto es un cliente pidiendo "todo".
MAX_REFERENCES_PER_REQUEST = 50

_AUDIO_PATH = "/api/v1/media/audio"
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


class AudioReference(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["audio"]
    asset_id: UUID
    profile: str = DEFAULT_PLAYBACK_PROFILE

    @field_validator("profile")
    @classmethod
    def _profile_must_be_published(cls, value: str) -> str:
        if value not in PLAYBACK_PROFILES:
            raise ValueError("perfil de reproducción desconocido")
        return value


class MediaTicketsBody(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[AudioReference] = Field(min_length=1, max_length=MAX_REFERENCES_PER_REQUEST)


def audio_url(asset_id: UUID, profile: str, ticket: str) -> str:
    """Ruta de bytes de ADR-0008 §5.2: `/api/v1/media/audio/{asset_id}?prf=&ticket=`."""
    query = urlencode({"prf": profile, "ticket": ticket}, quote_via=quote)
    return f"{_AUDIO_PATH}/{asset_id}?{query}"


def _rfc3339_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def build_media_tickets_router(
    playable_assets: PlayableAssets,
    keyring_provider: Callable[[], Keyring],
    *,
    clock: Callable[[], datetime] | None = None,
) -> APIRouter:
    """`keyring_provider` es una función y no el llavero: se resuelve al primer
    uso, no al construir la app (ver `app.py:_lazy_keyring`).
    """
    router = APIRouter()
    now_utc = clock or (lambda: datetime.now(timezone.utc))

    @router.post(
        "/api/v1/media/tickets",
        include_in_schema=False,
        **requires_permission(Permission.PLAYBACK_USE),
    )
    async def request_media_tickets(
        request: Request,
        body: MediaTicketsBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)

        # Sin duplicados y en el orden pedido: el mismo par no se firma dos veces.
        references = list(dict.fromkeys((item.asset_id, item.profile) for item in body.items))
        try:
            playable = await playable_assets.filter_playable(
                list(dict.fromkeys(asset_id for asset_id, _ in references))
            )
        except DatabaseUnavailableError:
            logger.error(
                "media.tickets: base de datos no disponible (request_id=%s)", request_id
            )
            response = problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
                request_id=request_id,
                retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )
            response.headers["Retry-After"] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
            return response

        try:
            keyring = keyring_provider()
        except ConfigurationError:
            # Sin llavero no se puede firmar nada. Se registra el hecho y no la
            # excepción: puede nombrar rutas de claves.
            logger.error("media.tickets: llavero no disponible (request_id=%s)", request_id)
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail="El servidor no puede emitir tickets en este momento.",
                request_id=request_id,
            )

        now = now_utc()
        tickets: list[dict[str, str]] = []
        unavailable: list[dict[str, str]] = []
        for asset_id, profile in references:
            reference = {"kind": "audio", "asset_id": str(asset_id), "profile": profile}
            if asset_id not in playable:
                unavailable.append(reference)
                continue
            ticket, expires_at = mint_audio_ticket(
                keyring,
                user_id=session.user_id,
                session_id=session.session_id,
                asset_id=str(asset_id),
                profile=profile,
                now=now,
            )
            tickets.append(
                {
                    **reference,
                    "ticket": ticket,
                    "expires_at": _rfc3339_utc(expires_at),
                    "url": audio_url(asset_id, profile, ticket),
                }
            )

        response = JSONResponse(
            status_code=200, content={"tickets": tickets, "unavailable": unavailable}
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    return router
