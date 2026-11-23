"""Paso 8 de la reconciliacion: el cierre (ADR-0004 §8.4 paso 8, ADR-0044 §6.3, M25 P4-9).

La reproduccion del espejo y la asercion del contador viven en `platform/security_journal/reconcile.py`
(`replay_journal_into_mirror`), que es el unico sitio que puede nombrar esas tablas. Aqui va lo que viene despues, en
el orden que fija el ADR: la compuerta no puede quedar abierta antes de que todo lo demas este hecho.

1. auditoria de la reconciliacion (actor `system`, solo recuentos),
2. `idle` con `last_reconciled_at`,
3. borrar el marcador S1,

todo en UNA transaccion y con el borrado antes del commit: un cierre a medias no deja una auditoria comitada con la
compuerta aun cerrada (el reintento la duplicaria).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.entry import AuditAction, AuditActor, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.store import record
from melora.backup.reconciliation_claim import assert_claim_held, mark_reconciled
from melora.backup.restore_plan import RESTORE_MARKER_NAME


@dataclass(frozen=True, slots=True)
class ReconciliationCounts:
    """Lo unico que el paso 8 audita: recuentos."""

    generations_replayed: int
    tombstones_restored: int
    users_disabled: int
    statuses_reapplied: int
    roles_reapplied: int
    permission_diffs_reapplied: int
    #: Sujetos inexistentes mas identidades resucitadas que el 4b dejo sin tocar.
    reapply_skipped: int
    #: Omisiones por decision: el Owner protegido que el diario habria desactivado o degradado.
    reapply_protected_owner_skipped: int
    #: Entradas `external_account_unlinked` del diario que la reaplicacion ejecuto (`ReapplyResult`): cuenta
    #: operaciones, no cuentas distintas, y una puede no borrar nada si la copia ya no traia el vinculo.
    external_accounts_unlinked: int = 0
    #: Cuentas que este paso paso de `ok` a `must_change` (`ReapplyResult.credentials_marked_must_change`).
    credentials_marked_must_change: int = 0


async def close_reconciliation(
    engine: AsyncEngine, *, claimant: str, instance_directory: Path, counts: ReconciliationCounts
) -> None:
    """Audita, borra el marcador S1 (si existe: la entrada por S2 no lo tiene) y deja la instancia en `idle`.

    `engine` conecta como `melora_owner`. Si la reclamacion ya no es nuestra, `ReconciliationClaimLost` se lanza antes
    de tocar el marcador.
    """
    async with engine.begin() as connection:
        await assert_claim_held(connection, claimant=claimant)
        await record(
            connection,
            AuditEntry(
                action=AuditAction.RESTORE_RECONCILED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=AuditActor.system(),
                change_summary=ChangeSummary.restore_reconciled(
                    counts.generations_replayed,
                    counts.tombstones_restored,
                    counts.users_disabled,
                    counts.statuses_reapplied,
                    counts.roles_reapplied,
                    counts.permission_diffs_reapplied,
                    counts.reapply_skipped,
                    counts.reapply_protected_owner_skipped,
                    counts.external_accounts_unlinked,
                    counts.credentials_marked_must_change,
                ),
            ),
        )
        await mark_reconciled(connection, claimant=claimant)
        # Antes del commit y no despues: si el borrado fallara tras comitar, S1 seguiria presente, la compuerta
        # diria «pendiente» y la siguiente reconciliacion duplicaria la auditoria. Asi, si falla no se comita nada.
        (instance_directory / RESTORE_MARKER_NAME).unlink(missing_ok=True)
