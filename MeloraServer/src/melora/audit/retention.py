"""La purga por retención de ADR-0006 §13.5.

Borra las entradas caducadas en lotes y escribe **una** entrada
`audit.retention.purged` (actor `system`) con el número de filas y el intervalo
de fechas, sin identidades.

## Una transacción por ejecución, lotes dentro

La purga corre como `melora_worker`, que tiene `INSERT` y `DELETE` sobre
`audit_event` y ningún `SELECT` (ADR-0004 §7.1). El borrado y la lectura de lo
que se borra los hace `audit_purge_expired_batch`, una función `SECURITY
DEFINER` (migración 0008); ver allí por qué no se le da `SELECT` al worker.

Los lotes acotan cada sentencia, pero **toda la ejecución es una sola
transacción**, y es una decisión de esta función, no del ADR: la alternativa
(un `COMMIT` por lote y la entrada resumen al final) deja, si el proceso muere
a mitad, filas borradas que ninguna entrada cuenta, y un rastro de auditoría al
que le faltan borrados es justo lo que §13.5 quiere evitar con su entrada
resumen. Con una transacción única:

- **Interrumpir es seguro.** Si el proceso muere, se deshace todo: ninguna fila
  borrada, ninguna entrada escrita, y la siguiente ejecución empieza de cero.
- **Repetir es seguro.** Una segunda ejecución solo encuentra lo que la primera
  no borró (nada, si terminó) y, si no borra nada, **no escribe entrada**: una
  purga que no purgó nada no es un hecho que registrar.
- **Dos ejecuciones simultáneas no se pisan:** la función salta las filas que
  la otra tiene bloqueadas, y cada resumen cuenta solo lo suyo.

El precio es una transacción larga si hay muchísimas filas caducadas a la vez.
Con el volumen de la auditoría (acciones administrativas y de seguridad, no
reproducciones) no es un coste real, y se prefiere a la pérdida de rastro.

La entrada resumen se escribe con `record`, **no** de forma tolerante: si no se
puede escribir, la transacción entera se deshace y no se borra nada. Para el
resto de las acciones M5b tolera un rastro roto (ver `store.py`); aquí la acción
*es* el rastro, y no hay nada que proteger de un fallo de auditoría.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
)
from melora.audit.store import record

DEFAULT_PURGE_BATCH_SIZE = 500

_PURGE_BATCH_SQL = text("SELECT * FROM audit_purge_expired_batch(:batch_size)")


@dataclass(frozen=True, slots=True)
class PurgeResult:
    deleted_count: int
    oldest_occurred_at: datetime | None
    newest_occurred_at: datetime | None


async def purge_expired_entries(
    engine: AsyncEngine,
    *,
    batch_size: int = DEFAULT_PURGE_BATCH_SIZE,
    batch_sql: TextClause = _PURGE_BATCH_SQL,
) -> PurgeResult:
    """Borra las entradas caducadas y devuelve cuántas y de qué fechas.

    `engine` debe conectar como `melora_worker`: la purga existe para ese rol y
    las pruebas la ejecutan con él. La única excepción es el paso 6 de la
    reconciliación (`backup/reconciliation_audit_retention.py`), que corre como
    `melora_app` y pasa `batch_sql` con su función guardada (migración 0080);
    la lógica de lotes y la entrada resumen son las mismas. Un fallo de base de datos se propaga tal
    cual (no se traduce a `DatabaseUnavailableError`, que es un error de
    petición HTTP): quien la ejecuta es un trabajo de mantenimiento que debe ver
    el error real.
    """
    deleted_count = 0
    oldest: datetime | None = None
    newest: datetime | None = None

    async with engine.connect() as connection:
        async with connection.begin():
            while True:
                batch = (
                    await connection.execute(batch_sql, {"batch_size": batch_size})
                ).one()
                if batch.deleted_count == 0:
                    break
                deleted_count += batch.deleted_count
                oldest = batch.oldest_occurred_at if oldest is None else min(oldest, batch.oldest_occurred_at)
                newest = batch.newest_occurred_at if newest is None else max(newest, batch.newest_occurred_at)
                if batch.deleted_count < batch_size:
                    break

            if deleted_count == 0:
                return PurgeResult(0, None, None)

            await record(
                connection,
                AuditEntry(
                    action=AuditAction.AUDIT_RETENTION_PURGED,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    change_summary=ChangeSummary.purge(deleted_count, oldest, newest),
                ),
            )

    return PurgeResult(deleted_count, oldest, newest)
