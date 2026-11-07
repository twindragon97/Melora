"""Foto de perfil (M24a-1b S4, m24a-users §2.3, B8).

- `PUT /api/v1/me/avatar`: cuerpo binario; el `Content-Type` no decide nada (el tipo sale de los bytes).
  El cuerpo se lee a trozos y se corta al pasar de `AVATAR_MAX_BYTES`: no se lee el resto.
- `DELETE /api/v1/me/avatar`: `204`, idempotente.
- `GET /api/v1/me/avatar` y `GET /api/v1/users/{user_id}/avatar`: la imagen. La segunda exige `users.read` o
  ser uno mismo; sin permiso responde `404` idéntico al de «no hay avatar» (403 ≡ 404: no revela quién tiene).

`Cache-Control: private, no-cache`: la URL no lleva versión, así que no hay `max-age` que valga.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from melora.identity.avatar_change import AvatarService, StoredAvatar
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.identity.profile_change import AccountUnavailable
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import (
    AVATAR_MAX_BYTES,
    AvatarRejected,
    AvatarRejection,
    process_avatar,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

ME_AVATAR_PATH = "/api/v1/me/avatar"
USER_AVATAR_PATH = "/api/v1/users/{user_id}/avatar"

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5
_NO_STORE = "no-store"
_AVATAR_CACHE_CONTROL = "private, no-cache"

_REJECTION_STATUS = {
    AvatarRejection.TOO_LARGE: (413, "Avatar demasiado grande"),
    AvatarRejection.UNSUPPORTED: (415, "Avatar no admitido"),
    AvatarRejection.TOO_MANY_PIXELS: (422, "Avatar con demasiados píxeles"),
}
_REJECTION_DETAIL = {
    AvatarRejection.TOO_LARGE: "La imagen supera los 2 MB.",
    AvatarRejection.UNSUPPORTED: "Sólo se admiten imágenes PNG o JPEG de un solo fotograma.",
    AvatarRejection.TOO_MANY_PIXELS: "La imagen tiene demasiados píxeles.",
}


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = _NO_STORE
    return response


def _rejection_response(rejection: AvatarRejection, request_id: str | None) -> Response:
    status_code, title = _REJECTION_STATUS[rejection]
    return _no_store(
        problem_response(
            status_code=status_code,
            title=title,
            code=rejection.value,
            detail=_REJECTION_DETAIL[rejection],
            request_id=request_id,
        )
    )


def _not_found(request_id: str | None) -> Response:
    # Mismo cuerpo para «no hay avatar», «ese usuario no existe» y «no tienes permiso».
    return _no_store(
        problem_response(
            status_code=404,
            title="Avatar no encontrado",
            code="users.avatar_not_found",
            detail="No hay avatar.",
            request_id=request_id,
        )
    )


def _unavailable(request_id: str | None) -> Response:
    logger.error("me.avatar: base de datos no disponible (request_id=%s)", request_id)
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return _no_store(response)


def _session_ended(request_id: str | None) -> Response:
    return _no_store(
        problem_response(
            status_code=401,
            title="No autenticado",
            code="auth.session_revoked",
            detail="La sesión ha terminado.",
            request_id=request_id,
        )
    )


def _image_response(avatar: StoredAvatar) -> Response:
    return Response(
        content=avatar.content,
        media_type=avatar.content_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": _AVATAR_CACHE_CONTROL},
    )


async def _read_capped_body(request: Request) -> bytes | None:
    """El cuerpo, o `None` si pasa de `AVATAR_MAX_BYTES`. Al pasarse deja de leer: no consume el resto."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isascii() and declared.isdigit():
        if int(declared) > AVATAR_MAX_BYTES:
            return None
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > AVATAR_MAX_BYTES:
            return None
    return bytes(body)


def build_me_avatar_router(
    service: AvatarService,
    image_cpu: ImageCpu,
    permission_store: PermissionStore,
    upload_rate_limiter: RefreshSessionRateLimiter,
) -> APIRouter:
    router = APIRouter()

    @router.put(ME_AVATAR_PATH, include_in_schema=False, **requires_session_only())
    async def put_avatar(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)
        # Antes de leer el cuerpo: un cliente que sube sin parar gasta CPU de imagen aunque la IP cambie.
        allowed, retry_after_seconds = upload_rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Se ha superado el límite de subidas para esta cuenta.",
                request_id=request_id,
                retry_after_s=retry_after_seconds,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_seconds)
            return _no_store(response)
        body = await _read_capped_body(request)
        if body is None:
            return _rejection_response(AvatarRejection.TOO_LARGE, request_id)
        try:
            avatar = await process_avatar(image_cpu, body)
        except AvatarRejected as rejected:
            return _rejection_response(rejected.rejection, request_id)
        try:
            result = await service.replace(
                user_id=session.user_id, session_id=session.session_id, avatar=avatar
            )
        except DatabaseUnavailableError:
            return _unavailable(request_id)
        if isinstance(result, AccountUnavailable):
            return _session_ended(request_id)
        logger.info("me.avatar: avatar cambiado (request_id=%s)", request_id)
        return _no_store(JSONResponse({"avatar_version": result.avatar_version}))

    @router.delete(ME_AVATAR_PATH, include_in_schema=False, **requires_session_only())
    async def delete_avatar(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)
        try:
            result = await service.remove(user_id=session.user_id, session_id=session.session_id)
        except DatabaseUnavailableError:
            return _unavailable(request_id)
        if isinstance(result, AccountUnavailable):
            return _session_ended(request_id)
        return _no_store(Response(status_code=204))

    @router.get(ME_AVATAR_PATH, include_in_schema=False, **requires_session_only())
    async def get_own_avatar(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        return await _serve(request, session.user_id)

    @router.get(USER_AVATAR_PATH, include_in_schema=False, **requires_session_only())
    async def get_user_avatar(
        request: Request,
        user_id: str,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)
        try:
            target = UUID(user_id)
        except ValueError:
            return _not_found(request_id)
        if target != session.user_id:
            try:
                effective = await permission_store.load(session.user_id, Role(session.role))
            except DatabaseUnavailableError:
                return _unavailable(request_id)
            except UnknownUserError:
                return _not_found(request_id)
            if not has_permission(effective.permissions, Permission.USERS_READ):
                return _not_found(request_id)
        return await _serve(request, target)

    async def _serve(request: Request, user_id: UUID) -> Response:
        request_id = getattr(request.state, "request_id", None)
        try:
            avatar = await service.read(user_id)
        except DatabaseUnavailableError:
            return _unavailable(request_id)
        if avatar is None:
            return _not_found(request_id)
        return _image_response(avatar)

    return router
