"""Regla de autoridad del emisor: quién puede sostener una invitación.

Función pura, sin E/S. La comparten `invitations/preview` (que revalida al emisor sin bloquear) y `register`
(que lo revalida bajo `FOR UPDATE`): las dos tienen que decidir lo mismo, o la app anunciaría una invitación
que el registro va a rechazar.
"""

from __future__ import annotations

from melora.identity.permissions import Permission, Role

ACTIVE_STATUS = "active"


def issuer_can_offer(
    *,
    issuer_status: str,
    issuer_role: Role,
    issuer_effective_permissions: frozenset[Permission],
    offered_role: Role,
) -> bool:
    """`True` si el emisor, tal como está hoy, puede respaldar una invitación con `offered_role`.

    Los permisos son los efectivos (paquete del rol más concesiones menos retiradas), no el rol a secas: a un
    Admin al que se le retiró `invitations.manage` sus invitaciones pendientes dejan de valer.
    """
    if issuer_status != ACTIVE_STATUS:
        return False
    if Permission.INVITATIONS_MANAGE not in issuer_effective_permissions:
        return False
    if offered_role is Role.LISTENER:
        return True
    # Ofrecer `admin` es asignar un rol de administrador: sólo el Owner (la CHECK de la tabla excluye `owner`).
    return offered_role is Role.ADMIN and issuer_role is Role.OWNER
