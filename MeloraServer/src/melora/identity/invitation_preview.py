"""Vista previa de una invitación, pública y sin efectos (M24a-3 S4, ADR-0039 §2).

Sólo lee: ni `failed_attempts` (eso es de `register`) ni bloqueos. Un código que no existe y uno con formato
basura dan la misma respuesta, sin motivo, para que no haya oráculo; el motivo sólo sale si el código es real.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.invitation_authority import issuer_can_offer
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Role
from melora.identity.redeem_code import code_hash, normalize_code
from melora.platform.errors import DatabaseUnavailableError

REASON_EXPIRED = "expired"
REASON_REVOKED = "revoked"
REASON_USED = "used"

_SELECT_SQL = text(
    "SELECT i.offered_role, i.expires_at, i.max_uses, i.uses, i.revoked_at, "
    "u.id AS issuer_id, u.display_name, u.role AS issuer_role, u.status AS issuer_status "
    "FROM invitation i JOIN app_user u ON u.id = i.created_by_user_id "
    "WHERE i.code_hash = :code_hash"
)


@dataclass(frozen=True, slots=True)
class InvitationPreview:
    valid: bool
    reason: str | None = None
    offered_role: Role | None = None
    inviter_display_name: str | None = None


_UNKNOWN = InvitationPreview(valid=False)


class InvitationPreviewService:
    """Una instancia por proceso `api`."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def preview(self, raw_code: str) -> InvitationPreview:
        normalized = normalize_code(raw_code)
        if normalized is None:
            return _UNKNOWN
        now = self._now()
        try:
            async with self._engine.connect() as connection:
                row = (
                    (await connection.execute(_SELECT_SQL, {"code_hash": code_hash(normalized)}))
                    .mappings()
                    .first()
                )
                if row is None:
                    return _UNKNOWN
                # Prioridad cuando concurren: revocada > usada > caducada.
                if row["revoked_at"] is not None:
                    return InvitationPreview(valid=False, reason=REASON_REVOKED)
                if row["uses"] >= row["max_uses"]:
                    return InvitationPreview(valid=False, reason=REASON_USED)
                if row["expires_at"] <= now:
                    return InvitationPreview(valid=False, reason=REASON_EXPIRED)
                issuer_role = Role(row["issuer_role"])
                offered_role = Role(row["offered_role"])
                permissions = await self._permission_store.load(
                    row["issuer_id"], issuer_role, connection=connection
                )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo consultar la invitación: la base de datos no respondió."
            ) from exc
        # N4: el emisor se revalida con la misma regla que `register`.
        if not issuer_can_offer(
            issuer_status=row["issuer_status"],
            issuer_role=issuer_role,
            issuer_effective_permissions=permissions.permissions,
            offered_role=offered_role,
        ):
            return InvitationPreview(valid=False, reason=REASON_REVOKED)
        return InvitationPreview(
            valid=True, offered_role=offered_role, inviter_display_name=row["display_name"]
        )
