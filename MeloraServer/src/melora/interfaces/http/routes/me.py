"""`GET /api/v1/me/bootstrap` (M5 §4, ADR-0011 §5).

Lo que el cliente necesita para dibujarse entero, en una sola llamada. Hasta
ahora la app **suponía** quién eras: copiaba el usuario de demostración de M0 y
le cambiaba tres campos, así que cualquiera que iniciase sesión se convertía en
Owner dentro de la aplicación. Esta es la llamada que lo sustituye.

Solo exige sesión. Leer **lo tuyo** no es ninguno de los 25 permisos del
catálogo y no debe serlo: un permiso para poder saber quién eres sería un
permiso que, si faltara, dejaría al usuario autenticado y sin poder dibujar
nada.
"""

from __future__ import annotations

import logging
from datetime import timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Role
from melora.identity.profile import ProfileReader
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.problem_json import problem_response
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


def build_me_router(
    permission_store: PermissionStore, profile_reader: ProfileReader
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/me/bootstrap",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def bootstrap(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        try:
            profile = await profile_reader.load(session.user_id)
            effective = await permission_store.load(
                session.user_id, Role(session.role)
            )
        except UnknownUserError:
            # La cuenta desapareció entre validar la sesión y leer el perfil.
            # `401` y no `404`: para el cliente la diferencia relevante es que
            # su sesión ya no sirve, y un `404` le haría reintentar con la
            # misma credencial muerta.
            logger.warning(
                "me.bootstrap: la cuenta ya no existe (request_id=%s)", request_id
            )
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except DatabaseUnavailableError:
            logger.error(
                "me.bootstrap: base de datos no disponible (request_id=%s)", request_id
            )
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="unavailable",
                detail=(
                    "No se pudo completar la operación: la base de datos no "
                    "está disponible."
                ),
                request_id=request_id,
            )

        return JSONResponse(
            status_code=200,
            content={
                "user": {
                    "id": str(profile.id),
                    "username": profile.username,
                    "display_name": profile.display_name,
                    "email": profile.email,
                    # Aditivo (M24a-1b S4): `null` si no hay avatar. Cambia con cada subida.
                    "avatar_version": profile.avatar_version,
                    # Dato de **presentación**. ADR-0006 §1 prohíbe autorizar
                    # por rol, no mostrarlo, y la interfaz aprobada enseña la
                    # etiqueta. El servidor no lee este campo para decidir
                    # nada: la autorización va por `permissions`.
                    "role": profile.role.value,
                    # RFC 3339 en UTC (ADR-0011 §1).
                    "created_at": profile.created_at.astimezone(
                        timezone.utc
                    ).isoformat().replace("+00:00", "Z"),
                },
                # Ordenados para que la respuesta sea estable entre llamadas:
                # un conjunto de Python no lo es, y una respuesta que cambia
                # de orden sin cambiar de contenido rompe cualquier
                # comparación byte a byte y ensucia los diagnósticos.
                "permissions": sorted(p.value for p in effective.permissions),
                "permissions_version": effective.version,
                # Vacío en M5 y presente a propósito: ADR-0011 §5 lo declara
                # el mecanismo de compatibilidad, y una lista vacía significa
                # "nada opcional anunciado", no error.
                "server_features": [],
            },
        )

    return router
