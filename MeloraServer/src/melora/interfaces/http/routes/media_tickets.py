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
from typing import Annotated, Literal
from urllib.parse import quote, urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import require_permission
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.media.artwork_interest import ArtworkInterest, needs_interest
from melora.media.artwork_states import ArtworkStates, ArtworkWireStatus
from melora.media.playable_assets import PlayableAssets
from melora.media.profiles import DEFAULT_PLAYBACK_PROFILE, PLAYBACK_PROFILES
from melora.media.artwork_virtual import is_unserved_virtual
from melora.media.ticket import mint_artwork_ticket, mint_audio_ticket
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

#: Una cola larga cabe de sobra; más que esto es un cliente pidiendo "todo".
MAX_REFERENCES_PER_REQUEST = 50

#: Más ids que esto es un cliente pidiendo "todo el catálogo" (spec M27 §1.8).
MAX_ARTWORK_IDS_PER_REQUEST = 200

_AUDIO_PATH = "/api/v1/media/audio"
_ARTWORK_URL_TEMPLATE = "/api/v1/media/artwork/{artwork_id}/{{profile}}?ticket={ticket}"
_require_playback_use = require_permission(Permission.PLAYBACK_USE)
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


class ArtworkReferences(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["artwork"]
    artwork_ids: list[UUID] = Field(min_length=1, max_length=MAX_ARTWORK_IDS_PER_REQUEST)


class MediaTicketsBody(BaseModel):
    """Audio: de 1 a 50 elementos. Carátulas: exactamente un elemento con sus ids.

    No se mezclan (spec M27 §1.8): cada rama tiene su permiso y su respuesta.
    """

    model_config = {"extra": "forbid"}

    items: list[Annotated[AudioReference | ArtworkReferences, Field(discriminator="kind")]] = (
        Field(min_length=1, max_length=MAX_REFERENCES_PER_REQUEST)
    )

    @model_validator(mode="after")
    def _artwork_goes_alone(self) -> MediaTicketsBody:
        if any(isinstance(item, ArtworkReferences) for item in self.items) and len(self.items) != 1:
            raise ValueError("una petición de carátulas lleva exactamente un elemento")
        return self


def audio_url(asset_id: UUID, profile: str, ticket: str) -> str:
    """Ruta de bytes de ADR-0008 §5.2: `/api/v1/media/audio/{asset_id}?prf=&ticket=`."""
    query = urlencode({"prf": profile, "ticket": ticket}, quote_via=quote)
    return f"{_AUDIO_PATH}/{asset_id}?{query}"


def artwork_url(artwork_id: UUID, ticket: str) -> str:
    """Plantilla con el literal `{profile}` que el cliente sustituye (spec M27 §2.1)."""
    return _ARTWORK_URL_TEMPLATE.format(
        artwork_id=artwork_id, ticket=quote(ticket, safe="")
    )


def _rfc3339_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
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


def _no_store(content: dict[str, object]) -> JSONResponse:
    response = JSONResponse(status_code=200, content=content)
    response.headers["Cache-Control"] = "no-store"
    return response


def _artwork_element(
    artwork_id: UUID,
    status: ArtworkWireStatus | None,
    signed: tuple[str, datetime] | None,
) -> dict[str, object]:
    """Un elemento con la forma de spec §2.1 sin `inherited`.

    Un id desconocido (`status is None`) sale como `pending` sin BlurHash y con
    URL firmada, igual que una fila conocida sin bytes (L1): no se distingue
    "no existe" de "aún no hay".
    """
    state = status.state if status else "pending"
    blurhash = status.blurhash if status else None
    if signed is None:
        return {
            "artwork_id": str(artwork_id),
            "state": state,
            "blurhash": blurhash,
            "url": None,
            "expires_at": None,
        }
    ticket, expires_at = signed
    return {
        "artwork_id": str(artwork_id),
        "state": state,
        "blurhash": blurhash,
        "url": artwork_url(artwork_id, ticket),
        "expires_at": _rfc3339_utc(expires_at),
    }


def build_media_tickets_router(
    playable_assets: PlayableAssets,
    artwork_states: ArtworkStates,
    keyring_provider: Callable[[], Keyring],
    *,
    clock: Callable[[], datetime] | None = None,
    interest: ArtworkInterest | None = None,
) -> APIRouter:
    """`keyring_provider` es una función y no el llavero: se resuelve al primer
    uso, no al construir la app (ver `app.py:_lazy_keyring`).

    La ruta declara solo sesión: las carátulas no piden `playback.use` y el
    audio lo exige dentro del handler, en su rama.
    """
    router = APIRouter()
    now_utc = clock or (lambda: datetime.now(timezone.utc))

    def keyring_or_unavailable(request_id: str | None) -> Keyring | JSONResponse:
        try:
            return keyring_provider()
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

    @router.post(
        "/api/v1/media/tickets",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def request_media_tickets(
        request: Request,
        body: MediaTicketsBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        first_item = body.items[0]

        if isinstance(first_item, ArtworkReferences):
            # Sin duplicados y en el orden pedido.
            artwork_ids = list(dict.fromkeys(first_item.artwork_ids))
            try:
                statuses = await artwork_states.resolve(artwork_ids)
            except DatabaseUnavailableError:
                logger.error(
                    "media.tickets: base de datos no disponible (request_id=%s)", request_id
                )
                return _database_unavailable_response(request_id)
            keyring = keyring_or_unavailable(request_id)
            if isinstance(keyring, JSONResponse):
                return keyring
            if interest is not None:
                # Un id desconocido sale `pending` sin BlurHash (L1), así que también se anota.
                interest.register(
                    session.session_id,
                    [
                        artwork_id
                        for artwork_id in artwork_ids
                        if (status := statuses.get(artwork_id)) is None
                        or needs_interest(status.state, status.blurhash)
                    ],
                )
            now = now_utc()
            artworks: list[dict[str, object]] = []
            for artwork_id in artwork_ids:
                status = statuses.get(artwork_id)
                signed = None
                state = status.state if status else "pending"
                if state != "unavailable" and not is_unserved_virtual(artwork_id, state):
                    signed = mint_artwork_ticket(
                        keyring,
                        user_id=session.user_id,
                        session_id=session.session_id,
                        artwork_id=str(artwork_id),
                        now=now,
                    )
                artworks.append(_artwork_element(artwork_id, status, signed))
            return _no_store({"artworks": artworks})

        await _require_playback_use(request, session)
        audio_items = [item for item in body.items if isinstance(item, AudioReference)]

        # Sin duplicados y en el orden pedido: el mismo par no se firma dos veces.
        references = list(dict.fromkeys((item.asset_id, item.profile) for item in audio_items))
        try:
            playable = await playable_assets.filter_playable(
                list(dict.fromkeys(asset_id for asset_id, _ in references))
            )
        except DatabaseUnavailableError:
            logger.error(
                "media.tickets: base de datos no disponible (request_id=%s)", request_id
            )
            return _database_unavailable_response(request_id)

        keyring = keyring_or_unavailable(request_id)
        if isinstance(keyring, JSONResponse):
            return keyring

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

        return _no_store({"tickets": tickets, "unavailable": unavailable})

    return router
