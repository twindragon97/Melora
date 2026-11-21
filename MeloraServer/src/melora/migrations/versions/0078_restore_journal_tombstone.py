"""`restore_journal_tombstone`: el paso 3 de la reconciliacion escribe tombstones sin que `melora_app` pueda (M25 P4-5).

Revision ID: 0078_restore_journal_tombstone
Revises: 0077_restore_reconciliation

Cuando se escribio esta migracion, ADR-0004 §8.4 mandaba que la reconciliacion corriera con `melora_app`, que
solo tiene `SELECT` sobre `user_tombstone` (0009 le quito el `INSERT`). La salida NO fue concederle el permiso:
es una funcion `SECURITY DEFINER`, propiedad de `melora_owner`, como el borrado de 0064
(docs/specifications/m25-backup.md, «El paso 3 no puede correr como `melora_app`...»).

**La enmienda de ADR-0004 §8.4 (M25 P4, ronda dos) cambio esa premisa:** la reconciliacion corre con
`melora_owner`, y la 0082 revoca el `EXECUTE` que esta migracion concede. La funcion **sigue haciendo falta**,
pero por el **guarda de estado** del punto 3, no por el privilegio: es lo que impide escribir tombstones con la
instancia sirviendo.

### Los tres guardas

1. `SET search_path = pg_catalog, pg_temp` y todo calificado `public.`: sin ello una funcion `SECURITY DEFINER`
   es un agujero (`melora_app` podria sombrear `user_tombstone` con una tabla temporal). Como en 0064.
2. `ON CONFLICT (subject_digest) DO NOTHING` y devuelve si inserto. La funcion NUNCA actualiza una fila
   existente: comparar `id`, `pseudonym` y `digest_key_version` con el diario es trabajo del codigo de Python.
3. **Solo funciona mientras una reconciliacion esta reclamada**: exige `restore_reconciliation.state = 'running'`
   y si no, falla (`ME018`). Este es el motivo de que la funcion sea aceptable: la capacidad privilegiada existe
   unicamente cuando la compuerta (S3) esta cerrada y la instancia no sirve. Con la instancia en `idle` no
   existe ninguna via para que `melora_app` fabrique un tombstone.

`EXECUTE` solo para el rol **configurado** de la aplicacion, resuelto con `validate_role_name(... db_app.user)`
igual que en las otras 56 migraciones. La version anterior usaba el nombre **literal** `melora_app` diciendo que
era «norma del proyecto»; era una cita mia aplanada y **la norma no existia** (medido el 2026-11-21: 56
migraciones usan el rol configurado y 3 el literal, y las 3 eran de P4). Esta migracion no crea tablas ni concede
`INSERT`.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0078_restore_journal_tombstone"
down_revision: Union[str, None] = "0077_restore_reconciliation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_RECONCILIATION_NOT_RUNNING = "ME018"
MESSAGE_RECONCILIATION_NOT_RUNNING = (
    "restore_journal_tombstone: no hay una reconciliacion reclamada (restore_reconciliation.state <> running) (M25 P4-5)"
)

_FUNCTION_SIGNATURE = "public.restore_journal_tombstone(uuid, bytea, integer, text, timestamptz)"

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION public.restore_journal_tombstone(
    p_id uuid,
    p_subject_digest bytea,
    p_digest_key_version integer,
    p_pseudonym text,
    p_deleted_at timestamptz
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    v_state text;
    v_inserted_id uuid;
BEGIN
    -- Guarda 3: solo con una reconciliacion reclamada. Con la instancia sirviendo, esto no existe.
    SELECT r.state INTO v_state FROM public.restore_reconciliation AS r WHERE r.id = 1;
    IF v_state IS DISTINCT FROM 'running' THEN
        RAISE EXCEPTION '{MESSAGE_RECONCILIATION_NOT_RUNNING}' USING ERRCODE = '{SQLSTATE_RECONCILIATION_NOT_RUNNING}';
    END IF;

    -- Guarda 2: nunca actualiza; si ya existe, no hace nada y lo dice.
    INSERT INTO public.user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at)
    VALUES (p_id, p_subject_digest, p_digest_key_version, p_pseudonym, p_deleted_at)
    ON CONFLICT (subject_digest) DO NOTHING
    RETURNING id INTO v_inserted_id;
    RETURN v_inserted_id IS NOT NULL;
END
$body$
"""


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
