"""Paso 6 de la reconciliacion: la retencion se aplica a la auditoria que trae el volcado (ADR-0004 §8.4, M25 P4-8b).

Corre como `melora_app`, que no puede ejecutar `audit_purge_expired_batch`: llama a `restore_purge_expired_audit`
(migracion 0080), que solo funciona con la reconciliacion reclamada. La logica de lotes y la entrada resumen
`audit.retention.purged` (actor `system`) son las de `audit.retention`, no una copia.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.retention import DEFAULT_PURGE_BATCH_SIZE, PurgeResult, purge_expired_entries

_RESTORE_PURGE_BATCH_SQL = text("SELECT * FROM public.restore_purge_expired_audit(:batch_size)")


async def apply_audit_retention(engine: AsyncEngine, *, batch_size: int = DEFAULT_PURGE_BATCH_SIZE) -> PurgeResult:
    """`engine` conecta como `melora_app` con la reconciliacion en `running`; en otro estado la funcion falla (ME020)."""
    return await purge_expired_entries(engine, batch_size=batch_size, batch_sql=_RESTORE_PURGE_BATCH_SQL)
