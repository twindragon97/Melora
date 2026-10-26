"""`GET /api/v1/media/artwork/{artwork_id}/{profile}` (M27 spec §1.7, S7a).

S7a puso la ruta y su autorización; S7b sirve los bytes: el derivado WebP del perfil
(nunca el original) y el *fetch-through* de las filas `pending`/`failed`. Lo que no se
puede servir a tiempo responde `404 artwork.pending` con `Retry-After: 5`; el `304` de
quien ya tiene la representación (`If-None-Match`) no genera nada.

Orden: la validación del perfil y del id y la autorización son dependencias de la ruta
(`capability.requires_artwork_ticket_or_session`) y corren antes que este handler, en
ese orden. Aquí se limita por sesión y por usuario (L2) y se resuelve el alias.

Un id desconocido se responde igual que una fila `pending` (L1): la ruta no sirve para
saber qué ids existen. Nunca aparece en la respuesta nada de ningún usuario.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Final
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from melora.interfaces.http.capability import requires_artwork_ticket_or_session
from melora.interfaces.http.media_authorization import ArtworkPrincipal
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.media.artwork_servable import ServableArtwork, ServableArtworkReader
from melora.media.artwork_states import wire_status
from melora.media.byte_range import if_none_match_matches
from melora.media.derivatives import (
    ArtworkDerivatives,
    DerivativeUnavailableError,
    OriginalMissingError,
)
from melora.media.image_cpu import ImageCpuBusyError
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

PENDING_RETRY_AFTER_SECONDS: Final = 5
#: Con `Authorization: Bearer` no hay ticket que acote la vida (spec §1.7).
BEARER_MAX_AGE_SECONDS: Final = 86_400
SESSION_LIMIT_PER_MINUTE: Final = 600
USER_LIMIT_PER_MINUTE: Final = 1200

_CONTENT_HASH_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS: Final = 5


def _problem(
    status_code: int, title: str, code: str, request: Request, retry_after_s: int | None = None
) -> JSONResponse:
    response = problem_response(
        status_code=status_code,
        title=title,
        code=code,
        detail="La carátula solicitada no está disponible.",
        request_id=getattr(request.state, "request_id", None),
        retry_after_s=retry_after_s,
    )
    if retry_after_s is not None:
        response.headers["Retry-After"] = str(retry_after_s)
    return response


def _pending(request: Request) -> JSONResponse:
    return _problem(
        404, "Carátula pendiente", "artwork.pending", request, PENDING_RETRY_AFTER_SECONDS
    )


def _cache_control(principal: ArtworkPrincipal, now: datetime) -> str:
    """`max-age` nunca supera lo que le queda al ticket que autorizó la petición."""
    if principal.ticket_expires_at is None:
        max_age = BEARER_MAX_AGE_SECONDS
    else:
        max_age = max(0, int((principal.ticket_expires_at - now).total_seconds()))
    return f"private, max-age={max_age}, immutable"


def build_media_artwork_router(
    reader: ServableArtworkReader,
    derivatives: ArtworkDerivatives,
    fetch_through: Callable[[UUID], Awaitable[None]],
    session_limiter: RefreshSessionRateLimiter | None = None,
    user_limiter: RefreshSessionRateLimiter | None = None,
    clock: Callable[[], datetime] | None = None,
) -> APIRouter:
    router = APIRouter()
    session_limiter = session_limiter or RefreshSessionRateLimiter(
        limit_per_minute=SESSION_LIMIT_PER_MINUTE
    )
    user_limiter = user_limiter or RefreshSessionRateLimiter(
        limit_per_minute=USER_LIMIT_PER_MINUTE
    )
    now_utc = clock or (lambda: datetime.now(timezone.utc))

    @router.get(
        "/api/v1/media/artwork/{artwork_id}/{profile}",
        include_in_schema=False,
        **requires_artwork_ticket_or_session(),
    )
    async def serve_artwork(request: Request, artwork_id: str, profile: str) -> Response:
        principal: ArtworkPrincipal = request.state.artwork_principal

        for limiter, key in (
            (session_limiter, str(principal.session_id)),
            (user_limiter, str(principal.user_id)),
        ):
            allowed, retry_after_s = limiter.hit(key)
            if not allowed:
                return _problem(
                    429, "Demasiadas peticiones", "rate_limited", request, retry_after_s
                )

        try:
            return await _serve(request, UUID(artwork_id), profile, principal)
        except DatabaseUnavailableError:
            logger.error("media.artwork: base de datos no disponible")
            return _problem(
                503,
                "Servicio no disponible",
                "unavailable",
                request,
                _DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )

    async def _serve(
        request: Request, artwork_id: UUID, profile: str, principal: ArtworkPrincipal
    ) -> Response:
        artwork = await reader.find(artwork_id)
        if artwork is not None and _wire_state(artwork) == "pending":
            # Fetch-through (R-M3): sólo adelanta lo que el paso 2 ya podría reclamar.
            await fetch_through(artwork.survivor_id)
            artwork = await reader.find(artwork_id)
        if artwork is None:
            return _pending(request)
        if artwork.survivor_is_alias:
            # La compresión de caminos lo impide (§1.5); si pasa, no se sigue un segundo salto.
            logger.error("media.artwork: la superviviente %s es un alias", artwork.survivor_id)
            return _pending(request)

        state = _wire_state(artwork)
        if state == "unavailable":
            return _problem(404, "Carátula no disponible", "artwork.unavailable", request)
        content_hash = artwork.content_hash
        if state != "available":
            return _pending(request)
        if content_hash is None or _CONTENT_HASH_PATTERN.fullmatch(content_hash) is None:
            logger.error("media.artwork: content_hash inválido en %s", artwork.survivor_id)
            return _pending(request)

        etag = f'"{content_hash}-{profile}"'
        headers = {"ETag": etag, "Cache-Control": _cache_control(principal, now_utc())}
        if if_none_match_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        try:
            body = await derivatives.render(content_hash, profile)
        except OriginalMissingError:
            # R-M1: `available` sin fichero no se arregla solo; se devuelve a `pending` y la
            # siguiente petición (o el paso de fondo) la vuelve a traer.
            logger.warning("media.artwork: %s available sin original en disco", artwork.survivor_id)
            await reader.mark_original_missing(artwork.survivor_id, content_hash)
            return _pending(request)
        except (ImageCpuBusyError, DerivativeUnavailableError):
            return _pending(request)
        return Response(content=body, media_type="image/webp", headers=headers)

    return router


def _wire_state(artwork: ServableArtwork) -> str:
    return wire_status(artwork.internal_state, is_evicted=artwork.is_evicted, blurhash=None).state
