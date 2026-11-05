"""`/api/v1/me/integrations/lastfm` (M21 S5, `docs/specifications/m21-lastfm-link.md` §1.1-§1.5).

Traduce HTTP sobre `LastFmLinkService`. Ninguna respuesta, error ni log lleva la `sk`, el token de
Last.fm, el secreto ni firma; `api_key` sólo aparece dentro de `authorize_url`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.lastfm.link_service import (
    LastFmAlreadyLinkedError,
    LastFmAuthErrorError,
    LastFmNotLinkedError,
    LastFmInstanceRejectedError,
    LastFmLinkService,
    LastFmNoPendingError,
    LastFmNotConfiguredError,
    LastFmUnavailableError,
    LinkStateView,
    LovedSyncNowLimitedError,
)
from melora.lastfm.loved_sync_status import LovedSyncStatus
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.lastfm_client import MANAGE_APPS_URL
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

LASTFM_PATH = "/api/v1/me/integrations/lastfm"
#: DM-8, por usuario y minuto. Fijos de momento: hacerlos configurables exige ajustar el despliegue.
START_RATE_LIMIT_PER_MINUTE = 6
CONFIRM_RATE_LIMIT_PER_MINUTE = 12
#: M22 §2.3, igual que `START_RATE_LIMIT_PER_MINUTE`.
RETRY_RATE_LIMIT_PER_MINUTE = 6


def state_body(view: LinkStateView) -> dict[str, object]:
    """§1.1: todas las claves siempre, `None` cuando no aplican."""
    pending = view.pending
    return {
        "state": view.state,
        "username": view.username,
        "linked_at": None if view.linked_at is None else format_contract_timestamp(view.linked_at),
        "pending": None
        if pending is None
        else {
            "authorize_url": pending.authorize_url,
            "expires_at": format_contract_timestamp(pending.expires_at),
            "callback_available": pending.callback_available,
        },
        "last_failure": view.last_failure,
        "instance": {
            "state": "configured" if view.instance_configured else "not_configured",
            "missing_settings": None
            if view.missing_settings is None
            else list(view.missing_settings),
        },
        "manage_apps_url": MANAGE_APPS_URL,
        "scrobbling": None
        if view.scrobbling is None
        else {
            "unconfirmed": view.scrobbling.unconfirmed,
            "discarded": view.scrobbling.discarded,
            "undelivered": view.scrobbling.undelivered,
        },
        "personalization": {
            "state": view.personalization.state,
            "reason_code": view.personalization.reason_code,
            "evaluated_at": None
            if view.personalization.evaluated_at is None
            else format_contract_timestamp(view.personalization.evaluated_at),
        },
        "loved_sync": None if view.loved_sync is None else _loved_sync_body(view.loved_sync),
    }


def _loved_sync_body(status: LovedSyncStatus) -> dict[str, object]:
    """M22b §4.1: todas las claves siempre, `None` cuando no aplican."""
    return {
        "state": status.state,
        "paused_reason": status.paused_reason,
        "total": status.total,
        "added": status.added,
        "pending": status.pending,
        "needs_pick": status.needs_pick,
        "not_found": status.not_found,
        "failed": status.failed,
        "last_synced_at": None
        if status.last_synced_at is None
        else format_contract_timestamp(status.last_synced_at),
        "sync_now_available_at": None
        if status.sync_now_available_at is None
        else format_contract_timestamp(status.sync_now_available_at),
    }


def _problem(
    status_code: int, code: str, title: str, request_id: str | None, retry_after_s: int | None = None
) -> JSONResponse:
    response = problem_response(
        status_code=status_code, title=title, code=code, detail=title,
        request_id=request_id, retry_after_s=retry_after_s,
    )
    if retry_after_s is not None:
        response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _rate_limited(request_id: str | None, retry_after_s: int) -> JSONResponse:
    return _problem(429, "rate_limited", "Demasiadas peticiones", request_id, retry_after_s)


def build_lastfm_link_router(
    service: LastFmLinkService,
    permission_store: PermissionStore,
    start_rate_limiter: RefreshSessionRateLimiter,
    confirm_rate_limiter: RefreshSessionRateLimiter,
    retry_rate_limiter: RefreshSessionRateLimiter | None = None,
) -> APIRouter:
    router = APIRouter()
    retry_limiter = retry_rate_limiter or RefreshSessionRateLimiter(
        limit_per_minute=RETRY_RATE_LIMIT_PER_MINUTE
    )

    async def _can_see_missing_settings(session: AuthenticatedSession) -> bool:
        # `missing_settings` sólo para quien administra el servidor (DM-5).
        effective = await permission_store.load(session.user_id, Role(session.role))
        return Permission.SERVER_SETTINGS_MANAGE in effective.permissions

    @router.get(LASTFM_PATH, include_in_schema=False, **requires_session_only())
    async def get_state(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            view = await service.read_state(
                session.user_id,
                include_missing_settings=await _can_see_missing_settings(session),
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id_of(request))
        return JSONResponse(status_code=200, content=state_body(view))

    @router.post(LASTFM_PATH + "/link", include_in_schema=False, **requires_session_only())
    async def post_link(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = start_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited(request_id, retry_after_s)
        try:
            view = await service.start(
                session.user_id,
                include_missing_settings=await _can_see_missing_settings(session),
            )
        except LastFmNotConfiguredError:
            return _problem(409, "lastfm_not_configured", "Last.fm no está configurado", request_id)
        except LastFmAlreadyLinkedError:
            return _problem(409, "lastfm_already_linked", "Ya hay una cuenta vinculada", request_id)
        except LastFmInstanceRejectedError:
            return _problem(
                502, "lastfm_instance_rejected", "Last.fm rechaza la clave de este servidor", request_id
            )
        except LastFmUnavailableError:
            return _problem(502, "lastfm_unavailable", "Last.fm no está disponible", request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=201, content=state_body(view))

    @router.post(LASTFM_PATH + "/link/confirm", include_in_schema=False, **requires_session_only())
    async def post_confirm(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = confirm_rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited(request_id, retry_after_s)
        try:
            view = await service.confirm(
                session.user_id,
                session.session_id,
                include_missing_settings=await _can_see_missing_settings(session),
            )
        except LastFmNotConfiguredError:
            return _problem(409, "lastfm_not_configured", "Last.fm no está configurado", request_id)
        except LastFmNoPendingError:
            return _problem(404, "lastfm_no_pending", "No hay ninguna vinculación en curso", request_id)
        except LastFmUnavailableError:
            return _problem(502, "lastfm_unavailable", "Last.fm no está disponible", request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content=state_body(view))

    @router.post(
        LASTFM_PATH + "/scrobbles/retry", include_in_schema=False, **requires_session_only()
    )
    async def post_retry_scrobbles(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = retry_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited(request_id, retry_after_s)
        try:
            view = await service.retry_scrobbles(
                session.user_id,
                include_missing_settings=await _can_see_missing_settings(session),
            )
        except LastFmNotLinkedError:
            return _problem(409, "lastfm_not_linked", "No hay ninguna cuenta vinculada", request_id)
        except LastFmAuthErrorError:
            return _problem(
                409, "lastfm_auth_error", "La cuenta de Last.fm necesita volver a vincularse", request_id
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content=state_body(view))

    @router.post(LASTFM_PATH + "/loved-sync", include_in_schema=False, **requires_session_only())
    async def post_loved_sync_now(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            view = await service.sync_loved_now(
                session.user_id,
                include_missing_settings=await _can_see_missing_settings(session),
            )
        except LastFmNotLinkedError:
            return _problem(409, "lastfm_not_linked", "No hay ninguna cuenta vinculada", request_id)
        except LastFmAuthErrorError:
            return _problem(
                409, "lastfm_auth_error", "La cuenta de Last.fm necesita volver a vincularse", request_id
            )
        except LovedSyncNowLimitedError as error:
            return _rate_limited(request_id, error.retry_after_s)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=202, content=state_body(view))

    @router.delete(
        LASTFM_PATH + "/link/pending", include_in_schema=False, **requires_session_only()
    )
    async def delete_pending(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        try:
            await service.cancel(session.user_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id_of(request))
        return Response(status_code=204)

    @router.delete(LASTFM_PATH + "/link", include_in_schema=False, **requires_session_only())
    async def delete_link(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> Response:
        try:
            await service.unlink(session.user_id, session.session_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_link: base de datos no disponible")
            return database_unavailable_response(request_id_of(request))
        return Response(status_code=204)

    return router
