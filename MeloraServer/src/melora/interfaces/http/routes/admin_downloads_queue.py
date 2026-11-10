"""`GET /api/v1/admin/downloads/queue` (M24c-1 S1, spec m24c-downloads §1.3).

Solo lectura; exige `downloads.queue.read`. Devuelve agregados (cifras, cuentas con su
número de jobs, pausa, freno), nunca jobs ni pistas. Todas las respuestas van `no-store`:
llevan nombres de cuentas y actividad. La cabecera la pone `ResponseHeadersMiddleware`
por prefijo (`_NO_STORE_PREFIXES`), tambien en los errores que salen de dependencias.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.acquisition.admin_queue import AdminQueueReader, admin_queue_body
from melora.identity.permission_store import ACTIVE_STATUS, PermissionStore
from melora.identity.permissions import Permission, has_permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import PermissionDeniedError, translate_permission_read_errors
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.admin_queue_interest import AdminQueueInterest

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


async def _recheck_permission_after_noting(
    request: Request, session: AuthenticatedSession
) -> None:
    """Relee el permiso tras anotar el interés (spec m24c-downloads §1.6.1).

    Entre la lectura de la guarda y `register` hay viajes a la base: si en ese hueco se confirma la
    retirada del permiso y se procesa `account.permissions_changed`, `forget_user` no encontró nada
    y la anotación viviría 90 s. Releer después cierra el hueco; falla cerrado, con los mismos
    errores (y por tanto el mismo 403/503) que la guarda. El olvido de la anotación ante cualquier
    salida no exitosa lo hace el llamador.
    """
    store: PermissionStore = request.app.state.permission_store
    with translate_permission_read_errors(Permission.DOWNLOADS_QUEUE_READ):
        current = await store.load_current(session.user_id)
    # Rol y estado frescos, no los de la sesión: la cuenta pudo degradarse o desactivarse en el hueco.
    if current.status != ACTIVE_STATUS or not has_permission(
        current.effective.permissions, Permission.DOWNLOADS_QUEUE_READ
    ):
        raise PermissionDeniedError(Permission.DOWNLOADS_QUEUE_READ)


def build_admin_downloads_queue_router(reader: AdminQueueReader, interest: AdminQueueInterest) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/downloads/queue",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_QUEUE_READ),
    )
    async def get_queue(
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
        register: bool = True,
    ) -> JSONResponse:
        # `register` (D-345) dice si esta llamada anota el interés de la sesión en los eventos de
        # admin (§1.5). Se anota en el cuerpo, es decir, después de la dependencia de permiso:
        # un 403 nunca llega aquí. Un valor no booleano da 422.
        if register:
            interest.register(session.session_id, session.user_id)
            try:
                await _recheck_permission_after_noting(request, session)
            except BaseException:
                # Falla cerrado ante cualquier salida (rol desconocido, cancelación...): la anotación
                # no debe sobrevivir 90 s a una relectura que no confirmó el permiso.
                interest.forget_session(session.session_id)
                raise
        request_id = getattr(request.state, "request_id", None)
        try:
            snapshot = await reader.read()
        except DatabaseUnavailableError:
            logger.error("admin.downloads.queue: base de datos no disponible (request_id=%s)", request_id)
            response = problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail="No se pudo completar la operación: la base de datos no está disponible.",
                request_id=request_id,
                retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )
            response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
            return response
        return JSONResponse(content=admin_queue_body(snapshot))

    return router
