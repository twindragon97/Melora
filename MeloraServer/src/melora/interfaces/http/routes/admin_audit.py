"""`GET /api/v1/admin/audit` (M5b §6 paso 8, ADR-0006 §13.6, ADR-0011 §3).

Es la **primera ruta de producción que declara un permiso real** del catálogo
congelado de ADR-0006 §1 (`audit.read`, Admin y Owner). Lo declara con
`requires_permission`, que entrega la declaración y la guarda juntas, así que
AT-7 ve por primera vez su caso positivo contra código de producción.

Es de **solo lectura**: no hay ni habrá aquí un `POST`, `PUT`, `PATCH` ni
`DELETE`, tampoco para el Owner (§13.6). Las únicas modificaciones de la
auditoría son internas (`pseudonymize_audit` y la purga por retención).

Traduce HTTP puro. Qué se lee y cómo se pagina vive en `audit/reading.py`; aquí
se valida la consulta contra una lista blanca cerrada y se proyecta cada fila.
La proyección **omite** las claves de identidad de una persona seudonimizada en
vez de enviarlas a `null`: un `user_id: null` junto a un seudónimo sigue
diciendo que esa fila alguna vez tuvo un usuario con cuenta, y la ausencia de la
clave es la única forma de que un cliente no pueda ni intentar leerla.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from pydantic import field_validator, model_validator

from melora.audit.entry import AuditAction, AuditResourceType
from melora.audit.reading import (
    DEFAULT_LIMIT,
    AuditActorFilter,
    AuditEventView,
    AuditFilters,
    AuditPerson,
    AuditReader,
    InvalidAuditActorFilterError,
    InvalidAuditCursorError,
    parse_actor_filter,
)
from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# Mismo valor que el resto de rutas (no es contrato, es el margen que esta
# implementación da tras un fallo de base de datos).
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

# `resource_id` es texto libre en la tabla (puede ser un id de instancia, de
# ajuste o de job), así que se acota a ASCII imprimible sin espacios y a una
# longitud razonable: es entrada del cliente que viaja a la base como parámetro.
_RESOURCE_ID_MAX_LENGTH = 128
_ACTOR_MAX_LENGTH = 64


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


class AuditListQuery(BaseModel):
    """Parámetros de la lista: una lista blanca cerrada, sin lenguaje de consulta.

    `extra="forbid"`: un parámetro que no existe (`?acton=...`) es un error, no
    un filtro ignorado en silencio que devolvería **toda** la auditoría a quien
    creía estar filtrando.
    """

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=DEFAULT_LIMIT, ge=1)
    cursor: str | None = None
    action: AuditAction | None = None
    action_family: Annotated[
        str | None, StringConstraints(min_length=1, max_length=32, pattern=r"^[a-z_]+$")
    ] = None
    resource_type: AuditResourceType | None = None
    resource_id: Annotated[
        str | None,
        StringConstraints(
            min_length=1, max_length=_RESOURCE_ID_MAX_LENGTH, pattern=r"^[\x21-\x7e]+$"
        ),
    ] = None
    # Con zona horaria obligatoria: un instante sin zona es ambiguo, y la
    # auditoría es el sitio donde esa ambigüedad cuesta más. Intervalo
    # semiabierto `[occurred_from, occurred_to)`.
    occurred_from: AwareDatetime | None = None
    occurred_to: AwareDatetime | None = None
    actor: Annotated[str | None, StringConstraints(min_length=1, max_length=_ACTOR_MAX_LENGTH)] = (
        None
    )

    @field_validator("actor")
    @classmethod
    def _actor_is_a_user_id_or_a_pseudonym(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                parse_actor_filter(value)
            except InvalidAuditActorFilterError as exc:
                raise ValueError(str(exc)) from exc
        return value

    @model_validator(mode="after")
    def _resource_id_needs_its_type(self) -> AuditListQuery:
        # La tabla lo exige también (`ck_audit_event_resource_id_needs_type`):
        # un `resource_id` sin tipo no identifica nada.
        if self.resource_id is not None and self.resource_type is None:
            raise ValueError("resource_id necesita resource_type.")
        if (
            self.occurred_from is not None
            and self.occurred_to is not None
            and self.occurred_from > self.occurred_to
        ):
            raise ValueError("occurred_from no puede ser posterior a occurred_to.")
        return self

    def to_filters(self) -> AuditFilters:
        actor: AuditActorFilter | None = (
            parse_actor_filter(self.actor) if self.actor is not None else None
        )
        return AuditFilters(
            action=self.action.value if self.action else None,
            action_family=self.action_family,
            resource_type=self.resource_type.value if self.resource_type else None,
            resource_id=self.resource_id,
            occurred_from=self.occurred_from,
            occurred_to=self.occurred_to,
            actor=actor,
        )


def _person_body(person: AuditPerson) -> dict[str, object]:
    body: dict[str, object] = {}
    if person.pseudonym is not None:
        body["pseudonym"] = person.pseudonym
    else:
        if person.user_id is not None:
            body["user_id"] = str(person.user_id)
        if person.display_name is not None:
            body["display_name"] = person.display_name
    if person.role_at_time is not None:
        body["role_at_time"] = person.role_at_time
    return body


def _event_body(event: AuditEventView) -> dict[str, object]:
    resource = (
        {"type": event.resource_type, "id": event.resource_id}
        if event.resource_type is not None
        else None
    )
    return {
        "id": str(event.id),
        "occurred_at": event.occurred_at.isoformat(),
        "action": event.action,
        "outcome": event.outcome,
        "resource": resource,
        "actor": {"kind": event.actor_kind, **_person_body(event.actor)},
        "target_user": (
            _person_body(event.target_user) if event.target_user is not None else None
        ),
        "change_summary": event.change_summary,
        "reason": event.reason,
        "reason_redacted": event.reason_redacted,
    }


def build_admin_audit_router(audit_reader: AuditReader) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/audit",
        include_in_schema=False,
        **requires_permission(Permission.AUDIT_READ),
    )
    async def list_audit_events(
        request: Request, params: Annotated[AuditListQuery, Query()]
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            page = await audit_reader.list_events(
                filters=params.to_filters(), limit=params.limit, cursor=params.cursor
            )
        except InvalidAuditCursorError:
            # Un cursor manipulado es entrada del cliente: `400`, nunca `500`
            # (ADR-0011 §3).
            return problem_response(
                status_code=400,
                title="Solicitud incorrecta",
                code="validation.invalid_cursor",
                detail="El cursor de paginación no es válido.",
                request_id=request_id,
            )
        except DatabaseUnavailableError:
            # Sin filtros ni identificadores en el log: pueden ser un `user_id`.
            logger.error("admin.audit.list: base de datos no disponible (request_id=%s)", request_id)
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

        return JSONResponse(
            status_code=200,
            content={
                "items": [_event_body(event) for event in page.items],
                "next_cursor": page.next_cursor,
            },
        )

    return router
