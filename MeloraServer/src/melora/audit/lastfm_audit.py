"""Entradas de auditoría de vincular y desvincular Last.fm (M21 spec §2.5, D-105).

Sólo el hecho y el usuario de Melora: ni el nombre de usuario de Last.fm, ni el
token, ni la `sk`. `ChangeSummary` no admite cadenas, así que no cabrían aunque
alguien lo intentara; el motivo de un fallo entra como miembro de enumeración.
"""

from __future__ import annotations

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
)
from melora.identity.lastfm_models import LastFmPendingOutcome


def linked_entry(actor: AuditActor) -> AuditEntry:
    return AuditEntry(
        action=AuditAction.LASTFM_LINKED,
        outcome=AuditOutcome.SUCCEEDED,
        actor=actor,
        change_summary=ChangeSummary.empty(),
    )


def unlinked_entry(actor: AuditActor) -> AuditEntry:
    return AuditEntry(
        action=AuditAction.LASTFM_UNLINKED,
        outcome=AuditOutcome.SUCCEEDED,
        actor=actor,
        change_summary=ChangeSummary.empty(),
    )


def purge_notice_dismissed_entry() -> AuditEntry:
    """Retirada del aviso de purgado desde la consola (D-399).

    Actor `system`, porque un comando de consola no tiene sesion y no se inventa una persona (mismo mecanismo que
    `lastfm.data_purged`, que tambien sale de la consola). **Que acredita:** que la retirada ocurrio, en una fila que
    quien solo puede escribir en el volumen de instancia no puede editar ni borrar, que es el agujero que el fichero
    de retiradas no tapa. **Que no acredita:** quien. En un contenedor el usuario del sistema suele ser `root`, asi que
    la fila no identifica a una persona."""
    return AuditEntry(
        action=AuditAction.LASTFM_PURGE_NOTICE_DISMISSED,
        outcome=AuditOutcome.SUCCEEDED,
        actor=AuditActor.system(),
        change_summary=ChangeSummary.empty(),
    )


def link_failed_entry(actor: AuditActor, outcome: LastFmPendingOutcome) -> AuditEntry:
    return AuditEntry(
        action=AuditAction.LASTFM_LINK_FAILED,
        outcome=AuditOutcome.FAILED,
        actor=actor,
        change_summary=ChangeSummary.lastfm_link_failed(outcome),
    )
