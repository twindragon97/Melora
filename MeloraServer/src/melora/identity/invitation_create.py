"""Crear una invitación.

`POST /api/v1/admin/invitations`. La ruta sólo traduce HTTP; aquí está la lógica:

1. Base del enlace (`MELORA_PUBLIC_URL` gana; si no, la del cliente validada).
2. Diario: la creación es expansiva (concede una vía de entrada), así que con el diario caído no se empieza.
   Sólo `preflight`: no se escribe ningún `kind` en el diario, por eso no hay `stage` ni `flush`.
3. Una transacción: se relee al emisor y sus permisos efectivos y se decide con `issuer_can_offer` (la misma
   regla de autoridad del emisor que preview/register), se inserta la fila con el
   hash del código y se escribe la auditoría.

El código en claro sólo existe en la respuesta: ni la auditoría ni los registros lo reciben, ni su hash.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Union
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.invitation_authority import issuer_can_offer
from melora.identity.link_base import InvalidLinkBase, link_base
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Role
from melora.identity.redeem_code import code_hash, format_code, generate_code
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass

#: Roles que una invitación puede ofrecer (el CHECK de `0062` impide `owner`).
OFFERABLE_ROLES = frozenset({Role.LISTENER, Role.ADMIN})

_SELECT_ISSUER_SQL = text("SELECT role, status FROM app_user WHERE id = :user_id FOR SHARE")
_INSERT_INVITATION_SQL = text(
    "INSERT INTO invitation (id, code_hash, offered_role, created_by_user_id, created_at, expires_at, "
    "max_uses, link_base_url) "
    "VALUES (:id, :code_hash, :offered_role, :created_by_user_id, :created_at, :expires_at, 1, :link_base_url)"
)


@dataclass(frozen=True, slots=True)
class InvitationCreated:
    id: UUID
    code: str
    link: str
    expires_at: datetime
    role: Role
    link_uses_public_url: bool


@dataclass(frozen=True, slots=True)
class RoleNotOfferable:
    """Un Admin pidió `admin`, o el emisor ya no puede invitar."""


@dataclass(frozen=True, slots=True)
class BaseUrlInvalid:
    pass


@dataclass(frozen=True, slots=True)
class JournalUnavailableForInvitation:
    """Crear es expansiva y el diario no está disponible; no se tocó nada."""


InvitationCreateResult = Union[
    InvitationCreated, RoleNotOfferable, BaseUrlInvalid, JournalUnavailableForInvitation
]


class InvitationCreateService:
    """Una instancia por proceso `api`. `public_url` es `load_public_url` (se lee en cada llamada)."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        journal_preflight: Callable[[KindClass], Exception | None],
        public_url: Callable[[], str | None],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._public_url = public_url
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def create(
        self,
        *,
        actor_id: UUID,
        session_id: UUID,
        role: Role,
        expires_in_days: int,
        client_base_url: str,
    ) -> InvitationCreateResult:
        public_url = self._public_url()
        try:
            base = link_base(public_url, client_base_url)
        except InvalidLinkBase:
            return BaseUrlInvalid()

        try:
            journal_failure = self._journal_preflight(KindClass.EXPANSIVE)
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; cualquier fallo del diario cuenta igual
            return JournalUnavailableForInvitation()
        if journal_failure is not None:
            return JournalUnavailableForInvitation()

        normalized = generate_code()
        now = self._now()
        invitation_id = uuid4()
        expires_at = now + timedelta(days=expires_in_days)
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    issuer = (
                        await connection.execute(_SELECT_ISSUER_SQL, {"user_id": actor_id})
                    ).mappings().first()
                    if issuer is None:
                        return RoleNotOfferable()
                    issuer_role = Role(issuer["role"])
                    # Bajo el `FOR SHARE`: un degradado o un permiso retirado que la revocación por pérdida de autoridad ya procesó se ve aquí.
                    permissions = await self._permission_store.load(
                        actor_id, issuer_role, connection=connection
                    )
                    if not issuer_can_offer(
                        issuer_status=issuer["status"],
                        issuer_role=issuer_role,
                        issuer_effective_permissions=permissions.permissions,
                        offered_role=role,
                    ):
                        return RoleNotOfferable()

                    await connection.execute(
                        _INSERT_INVITATION_SQL,
                        {
                            "id": invitation_id,
                            "code_hash": code_hash(normalized),
                            "offered_role": role.value,
                            "created_by_user_id": actor_id,
                            "created_at": now,
                            "expires_at": expires_at,
                            "link_base_url": base,
                        },
                    )
                    actor = await load_audit_actor(
                        connection, user_id=actor_id, session_id=session_id
                    )
                    # `record` y no `best_effort_audit`: una invitación sin rastro no debe poder existir.
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.INVITATIONS_CREATE,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.invitation_role(role),
                            resource=AuditResource(AuditResourceType.INVITE, invitation_id),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo crear la invitación: la base de datos no respondió."
            ) from exc

        return InvitationCreated(
            id=invitation_id,
            code=format_code(normalized),
            link=f"{base}/invite/{format_code(normalized)}",
            expires_at=expires_at,
            role=role,
            link_uses_public_url=bool(public_url),
        )
