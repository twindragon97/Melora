"""Ajuste de retención de la auditoría (M5b §6 paso 7, ADR-0006 §13.5).

- `GET /api/v1/admin/settings/audit-retention`: `server.settings.read`.
- `PUT /api/v1/admin/settings/audit-retention`: `server.settings.manage`,
  reautenticación reciente (§8) y queda auditado con `record`, el modo estricto
  (`audit/store.py`): si el rastro no se puede escribir, el valor no cambia.

Es la **única** operación crítica de M5b; las demás de §8 llegan con M24a y M24b.
Cada operación declara su permiso con la forma que le corresponde
(`requires_permission` la lectura, `requires_recent_reauth` el cambio), así que
AT-4 y AT-7 las ven sin excepciones.

Es un `PUT` de un recurso de una sola fila, idempotente: repetir el mismo valor
deja el mismo estado. El mínimo lo decide la base de datos
(`audit/retention_setting.py`); aquí solo se traduce su rechazo a `422`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from melora.audit.retention_setting import AuditRetentionSetting, RetentionBelowMinimumError
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission, requires_recent_reauth
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

# Cota de cordura, no política: el valor llega a `occurred_at + N días` en
# PostgreSQL y a una columna `integer`, y un número absurdo acabaría en un error
# de desbordamiento (un `500`) en vez de en un `422`. Cien años. El mínimo, en
# cambio, **no** se comprueba aquí: lo decide la base de datos.
_RETENTION_DAYS_SANITY_MAXIMUM = 36_500


class AuditRetentionBody(BaseModel):
    """Entero estricto: `"365"` y `true` no son un número de días, aunque Pydantic los coaccionara."""

    model_config = ConfigDict(extra="forbid")

    retention_days: int = Field(strict=True, le=_RETENTION_DAYS_SANITY_MAXIMUM)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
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


def build_admin_settings_router(retention_setting: AuditRetentionSetting) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/settings/audit-retention",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_SETTINGS_READ),
    )
    async def read_audit_retention(request: Request) -> JSONResponse:
        request_id = _request_id(request)
        try:
            retention_days = await retention_setting.read()
        except DatabaseUnavailableError:
            logger.error(
                "admin.settings.audit_retention.read: base de datos no disponible "
                "(request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content={"retention_days": retention_days})

    @router.put(
        "/api/v1/admin/settings/audit-retention",
        include_in_schema=False,
        **requires_recent_reauth(Permission.SERVER_SETTINGS_MANAGE),
    )
    async def change_audit_retention(
        body: AuditRetentionBody,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            change = await retention_setting.change(
                actor_user_id=session.user_id,
                actor_session_id=session.session_id,
                new_days=body.retention_days,
            )
        except RetentionBelowMinimumError:
            # Misma forma que el `422` de validación de FastAPI
            # (`error_handlers._handle_validation_error`): un cliente que ya sabe
            # pintar errores por campo no necesita un caso aparte.
            return problem_response(
                status_code=422,
                title="Datos inválidos",
                code="validation_error",
                detail="Los datos enviados no son válidos.",
                request_id=request_id,
                extra={"errors": [{"field": "retention_days", "code": "below_minimum"}]},
            )
        except DatabaseUnavailableError:
            # Mensaje fijo y sin el valor pedido: lo único que debe acabar en el log.
            logger.error(
                "admin.settings.audit_retention.change: no se pudo aplicar ni auditar "
                "el cambio (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200,
            content={
                "retention_days": change.new_days,
                "previous_retention_days": change.previous_days,
            },
        )

    return router
