"""Paso 7 de la reconciliacion: verificacion en fallo cerrado (ADR-0004 §8.4, M25 P4-8).

Recalcula desde cero y comprueba que no queda rastro de ninguna identidad con tombstone vigente. No se fia de los
recuentos de los pasos 4 y 5: su sentido es desconfiar de ellos.

Disciplina de ADR-0006 §13.4: el tombstone guarda un digest, no el `user_id`, asi que aqui NO se puede resolver un
`user_id` desde el tombstone. La verificacion va al reves: recorre las tablas, y por cada `user_id` que encuentra
calcula su digest (con cada version de clave presente en los registros vigentes) y mira si coincide. Ningun mensaje
lleva `user_id` ni digest: solo tabla, columna y recuento de filas.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.tombstone import compute_subject_digest
from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import EffectiveRecord, JournalReconciliationError

# Ademas del registro de §7: la identidad misma y las dos columnas de usuario de la auditoria.
# `catalog_merge_moved_row` (CASCADE_DELETED_USER_TABLES) NO se recorre, y la razon es SOLO esta: su FK es
# ON DELETE CASCADE hacia `app_user`, asi que no puede sobrevivir a la fila de `app_user`, que SI se verifica aqui.
# Antes el comentario daba tambien que `melora_app` no tiene privilegios sobre ella (ADR-0043). Esa razon ya no
# vale --la reconciliacion corre como propietario desde la enmienda de ADR-0004 §8.4-- y la conclusion aguanta por
# la otra. Queda dicho para que nadie recupere el argumento caduco.
_FIXED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("app_user", "id"),
    ("audit_event", "actor_user_id"),
    ("audit_event", "target_user_id"),
)


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Cuantas columnas se recorrieron. Solo recuentos."""

    columns_checked: int


def _columns_to_verify() -> list[tuple[str, str]]:
    return [*USER_SCOPED_TABLES.items(), *_FIXED_COLUMNS]


async def verify_no_residue(
    connection: AsyncConnection, keyring: Keyring, records: list[EffectiveRecord]
) -> VerificationResult:
    """Lanza `JournalReconciliationError` si alguna columna conserva un `user_id` con tombstone vigente."""
    digests_by_version: dict[int, set[bytes]] = {}
    for record in records:
        digests_by_version.setdefault(record.digest_key_version, set()).add(record.subject_digest)

    columns = _columns_to_verify()
    residues: list[str] = []
    for table, column in columns:
        # Nombres de tabla y columna salen de constantes del codigo, nunca de entrada externa.
        rows = (
            await connection.execute(
                text(f'SELECT "{column}" AS user_id, count(*) AS row_count FROM "{table}" WHERE "{column}" IS NOT NULL GROUP BY 1')
            )
        ).all()
        residue_rows = sum(
            row.row_count for row in rows if _has_live_tombstone(keyring, row.user_id, digests_by_version)
        )
        if residue_rows:
            residues.append(f"{table}.{column}={residue_rows}")
    if residues:
        raise JournalReconciliationError(
            "la verificacion encontro residuos de identidades con tombstone: " + ", ".join(residues)
        )
    return VerificationResult(columns_checked=len(columns))


def _has_live_tombstone(keyring: Keyring, user_id: uuid.UUID, digests_by_version: dict[int, set[bytes]]) -> bool:
    return any(
        compute_subject_digest(keyring, user_id, key_version=version) in digests
        for version, digests in digests_by_version.items()
    )
