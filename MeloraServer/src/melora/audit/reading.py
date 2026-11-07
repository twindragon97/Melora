"""Lectura de `audit_event` para `GET /api/v1/admin/audit` (ADR-0006 §13.6).

Solo lectura, y solo `audit_event`. Esa segunda restricción es la que hace
que un seudónimo no se pueda resolver a un usuario, y no es un descuido de
quien escribió la consulta sino una propiedad de este módulo:

- **No lee `user_tombstone`.** El tombstone es la única tabla donde un
  seudónimo y un `subject_digest` conviven; sin esa tabla en ninguna
  consulta, ni siquiera un fallo futuro de proyección podría sacar de aquí
  nada que enlace un seudónimo con una persona.
- **No une con `app_user`.** Una fila seudonimizada tiene `actor_user_id` en
  `NULL` (la restricción `ck_audit_event_actor_identity_exclusive` impide que
  tenga identidad y seudónimo a la vez), así que no hay clave por la que
  unir, y una unión por cualquier otra cosa (nombre, rol) resolvería a la
  persona por aproximación.
- **Filtrar por seudónimo es una igualdad de texto contra
  `actor_pseudonym`**, no una búsqueda del usuario que hay detrás. Filtrar por
  un `user_id` de un usuario ya eliminado devuelve cero filas: la fila ya no
  lo contiene, y por tanto el filtro tampoco puede usarse como oráculo
  ("¿este seudónimo era este usuario?").

`melora_app` sí tiene `SELECT` sobre `user_tombstone` (lo necesita la
eliminación de cuentas), así que el privilegio de base de datos no impide
leerla desde aquí. Lo impide que ninguna sentencia de este módulo la nombre, y
`tests/integration/test_admin_audit_route.py` lo comprueba sobre las sentencias
que se ejecutan de verdad.

El SQL se compone solo con fragmentos constantes; todo valor del cliente viaja
como parámetro enlazado.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.errors import DatabaseUnavailableError, MeloraError

#: ADR-0011 §3: mismo límite por defecto y máximo que el resto de listas.
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# Igual que el `CHECK` `ck_user_tombstone_pseudonym_format` de la migración
# `0007`. Se repite aquí en vez de importarlo de `tombstone.py` para que este
# módulo no dependa de la tabla de tombstones ni de su código; una prueba
# mantiene las dos definiciones juntas.
_PSEUDONYM_PATTERN = re.compile(r"deleted-user:[0-9A-HJKMNP-TV-Z]{26}")

_CURSOR_FIELD_SEPARATOR = "\x1f"
# Un cursor legítimo mide unos 80 caracteres (microsegundos + UUID en base64).
# El tope acota lo que un cliente puede hacer decodificar al servidor.
_CURSOR_MAX_LENGTH = 200
# Microsegundos desde la época en decimal. Con 18 dígitos se llega al año
# 33658 con holgura, más que el 9999 que admite `datetime`; lo que pase de
# ahí lo rechaza `_decode_cursor` como cursor inválido.
_CURSOR_DECODED_PATTERN = re.compile(
    r"(?P<microseconds>[0-9]{1,18})" + _CURSOR_FIELD_SEPARATOR + r"(?P<id>[0-9a-f-]{36})"
)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MICROSECOND = timedelta(microseconds=1)


class InvalidAuditCursorError(MeloraError):
    """Un `cursor` de paginación no se pudo decodificar (ADR-0011 §3)."""


class InvalidAuditActorFilterError(MeloraError):
    """El filtro `actor` no es un UUID ni un seudónimo con el formato de §13.2."""


@dataclass(frozen=True, slots=True)
class AuditActorFilter:
    """Actor por el que filtrar: **o** un usuario existente **o** un seudónimo."""

    user_id: UUID | None = None
    pseudonym: str | None = None


def parse_actor_filter(raw: str) -> AuditActorFilter:
    """Decide si `raw` es un `user_id` o un seudónimo, y rechaza todo lo demás.

    La decisión es por forma, no por búsqueda: no consulta si el usuario o el
    seudónimo existen. Un identificador sin filas devuelve una página vacía,
    igual que uno inexistente, y así la respuesta no distingue «este usuario
    nunca actuó» de «este usuario fue eliminado».
    """
    if _PSEUDONYM_PATTERN.fullmatch(raw):
        return AuditActorFilter(pseudonym=raw)
    try:
        return AuditActorFilter(user_id=UUID(raw))
    except ValueError as exc:
        raise InvalidAuditActorFilterError(
            "El actor debe ser un identificador de usuario o un seudónimo."
        ) from exc


@dataclass(frozen=True, slots=True)
class AuditFilters:
    """Los filtros de la lista blanca de §13.6. Todos opcionales y combinables."""

    action: str | None = None
    # Primer segmento de la acción (`users` para `users.disable`): las
    # pantallas 11 / D11 filtran por familia (Accounts, Sign-ins), no por acción.
    action_family: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    occurred_from: datetime | None = None
    occurred_to: datetime | None = None
    actor: AuditActorFilter | None = None


@dataclass(frozen=True, slots=True)
class AuditPerson:
    """Actor u objetivo tal como los guarda la fila: identidad **o** seudónimo.

    Nunca los dos. Si hay seudónimo el `user_id` y el nombre se descartan aquí
    aunque la fila los trajera, de modo que la capa HTTP no puede filtrarlos
    por un descuido de proyección.
    """

    user_id: UUID | None
    display_name: str | None
    role_at_time: str | None
    pseudonym: str | None


@dataclass(frozen=True, slots=True)
class AuditEventView:
    id: UUID
    occurred_at: datetime
    action: str
    outcome: str
    resource_type: str | None
    resource_id: str | None
    actor_kind: str
    actor: AuditPerson
    target_user: AuditPerson | None
    change_summary: dict[str, object]
    reason: str | None
    reason_redacted: bool


@dataclass(frozen=True, slots=True)
class AuditPage:
    items: tuple[AuditEventView, ...]
    next_cursor: str | None


def _encode_cursor(occurred_at: datetime, event_id: UUID) -> str:
    microseconds = (occurred_at - _EPOCH) // _ONE_MICROSECOND
    payload = f"{microseconds}{_CURSOR_FIELD_SEPARATOR}{event_id}"
    return base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    if len(cursor) > _CURSOR_MAX_LENGTH:
        raise InvalidAuditCursorError("El cursor de paginación es demasiado largo.")
    try:
        payload = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise InvalidAuditCursorError("El cursor de paginación no es un base64url válido.") from exc

    # `fullmatch` sobre un patrón cerrado rechaza de una vez los caracteres de
    # control, `\x00` incluido (PostgreSQL no puede comparar un `text` con él) y
    # cualquier relleno que no sea la forma exacta que produce `_encode_cursor`.
    match = _CURSOR_DECODED_PATTERN.fullmatch(payload)
    if match is None:
        raise InvalidAuditCursorError("El cursor de paginación no tiene la forma esperada.")
    try:
        occurred_at = _EPOCH + timedelta(microseconds=int(match["microseconds"]))
        event_id = UUID(match["id"])
    except (ValueError, OverflowError) as exc:
        raise InvalidAuditCursorError("El cursor de paginación trae un valor fuera de rango.") from exc
    return occurred_at, event_id


def _clamp_limit(limit: int) -> int:
    return min(max(limit, 1), MAX_LIMIT)


_SELECT_SQL = (
    "SELECT id, occurred_at, action, outcome, resource_type, resource_id, "
    "actor_kind, actor_user_id, actor_display_name, actor_role_at_time, actor_pseudonym, "
    "target_user_id, target_display_name, target_role_at_time, target_pseudonym, "
    "change_summary, reason, reason_redacted "
    "FROM audit_event"
)
# Newest first con desempate por `id`: las entradas de una misma transacción
# comparten `occurred_at` (`now()` es el inicio de la transacción), y sin
# desempate dos lecturas de la misma página podrían devolverlas en orden
# distinto y un recorrido por cursor saltaría o repetiría filas. El orden
# coincide con el índice `ix_audit_event_occurred_at_id` de la migración `0007`.
_ORDER_SQL = " ORDER BY occurred_at DESC, id DESC LIMIT :fetch_limit"


def _build_query(filters: AuditFilters, cursor: str | None) -> tuple[str, dict[str, object]]:
    conditions: list[str] = []
    parameters: dict[str, object] = {}

    if filters.action is not None:
        conditions.append("action = :action")
        parameters["action"] = filters.action
    if filters.action_family is not None:
        conditions.append("split_part(action, '.', 1) = :action_family")
        parameters["action_family"] = filters.action_family
    if filters.resource_type is not None:
        conditions.append("resource_type = :resource_type")
        parameters["resource_type"] = filters.resource_type
    if filters.resource_id is not None:
        conditions.append("resource_id = :resource_id")
        parameters["resource_id"] = filters.resource_id
    if filters.occurred_from is not None:
        conditions.append("occurred_at >= :occurred_from")
        parameters["occurred_from"] = filters.occurred_from
    if filters.occurred_to is not None:
        conditions.append("occurred_at < :occurred_to")
        parameters["occurred_to"] = filters.occurred_to
    if filters.actor is not None:
        if filters.actor.user_id is not None:
            conditions.append("actor_user_id = :actor_user_id")
            parameters["actor_user_id"] = filters.actor.user_id
        else:
            conditions.append("actor_pseudonym = :actor_pseudonym")
            parameters["actor_pseudonym"] = filters.actor.pseudonym
    if cursor is not None:
        cursor_at, cursor_id = _decode_cursor(cursor)
        conditions.append("(occurred_at, id) < (:cursor_at, :cursor_id)")
        parameters["cursor_at"] = cursor_at
        parameters["cursor_id"] = cursor_id

    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return _SELECT_SQL + where + _ORDER_SQL, parameters


def _person(
    *,
    user_id: UUID | None,
    display_name: str | None,
    role_at_time: str | None,
    pseudonym: str | None,
) -> AuditPerson:
    if pseudonym is not None:
        return AuditPerson(
            user_id=None, display_name=None, role_at_time=role_at_time, pseudonym=pseudonym
        )
    return AuditPerson(
        user_id=user_id, display_name=display_name, role_at_time=role_at_time, pseudonym=None
    )


def _view(row: dict[str, object]) -> AuditEventView:
    has_target = row["target_user_id"] is not None or row["target_pseudonym"] is not None
    return AuditEventView(
        id=row["id"],  # type: ignore[arg-type]
        occurred_at=row["occurred_at"],  # type: ignore[arg-type]
        action=row["action"],  # type: ignore[arg-type]
        outcome=row["outcome"],  # type: ignore[arg-type]
        resource_type=row["resource_type"],  # type: ignore[arg-type]
        resource_id=row["resource_id"],  # type: ignore[arg-type]
        actor_kind=row["actor_kind"],  # type: ignore[arg-type]
        actor=_person(
            user_id=row["actor_user_id"],  # type: ignore[arg-type]
            display_name=row["actor_display_name"],  # type: ignore[arg-type]
            role_at_time=row["actor_role_at_time"],  # type: ignore[arg-type]
            pseudonym=row["actor_pseudonym"],  # type: ignore[arg-type]
        ),
        target_user=(
            _person(
                user_id=row["target_user_id"],  # type: ignore[arg-type]
                display_name=row["target_display_name"],  # type: ignore[arg-type]
                role_at_time=row["target_role_at_time"],  # type: ignore[arg-type]
                pseudonym=row["target_pseudonym"],  # type: ignore[arg-type]
            )
            if has_target
            else None
        ),
        change_summary=row["change_summary"],  # type: ignore[arg-type]
        reason=row["reason"],  # type: ignore[arg-type]
        reason_redacted=row["reason_redacted"],  # type: ignore[arg-type]
    )


class AuditReader:
    """Lectura paginada de la auditoría. No tiene ningún método de escritura."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_events(
        self,
        *,
        filters: AuditFilters,
        limit: int = DEFAULT_LIMIT,
        cursor: str | None = None,
    ) -> AuditPage:
        effective_limit = _clamp_limit(limit)
        sql, parameters = _build_query(filters, cursor)
        parameters["fetch_limit"] = effective_limit + 1

        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(text(sql), parameters)).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la auditoría: la base de datos no respondió."
            ) from exc

        # Una fila de más indica que hay página siguiente sin un `COUNT`: la
        # API no devuelve totales (ADR-0011 §3), y esa fila solo aporta la
        # clave del cursor.
        has_more = len(rows) > effective_limit
        page_rows = rows[:effective_limit]
        next_cursor = (
            _encode_cursor(page_rows[-1]["occurred_at"], page_rows[-1]["id"]) if has_more else None
        )
        return AuditPage(items=tuple(_view(dict(row)) for row in page_rows), next_cursor=next_cursor)
