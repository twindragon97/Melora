"""`delete_user_account` con modo reconciliacion: la fase B de purga no vuelve a escribir en el diario (M25 P4-7).

Revision ID: 0079_delete_user_reconciling
Revises: 0078_restore_journal_tombstone

ADR-0004 §8.5 manda que la purga use LA MISMA rutina que el borrado normal. Pero la 0064 sube
`journal_generation` e inserta `user_deleted` en el espejo, y en una reconciliacion esos borrados YA estan en el
diario: llamarla tal cual duplicaria entradas y romperia la asercion del paso 8 (`journal_generation =
max(H_db, J_max)`). Ver docs/specifications/m25-backup.md, «El paso 5 no puede llamar la rutina de borrado tal cual».

### Como queda

- `public.delete_user_account(uuid, text, boolean)`: el cuerpo de la 0064 con un parametro `p_reconciling`.
- `public.delete_user_account(uuid, text)`: sigue existiendo, como envoltorio que pasa `false`. Conserva la firma,
  el `EXECUTE` y el comportamiento de quien ya la llama.

### Lo que cambia con `p_reconciling = true` (y NADA mas)

1. Solo funciona con la reconciliacion reclamada (`restore_reconciliation.state = 'running'`, `ME019`). Es la misma
   razon que hace aceptable la 0078: la capacidad existe unicamente con la compuerta cerrada y la instancia sin servir.
2. Se omite la comprobacion A2/N1 (la entrada `users.delete`): la reconciliacion no escribe una entrada por identidad,
   se audita UNA vez en el paso 8. Esta omision solo es posible por (1).
3. El tombstone se inserta con `ON CONFLICT (subject_digest) DO NOTHING` y no falla si existe (`ME011` no aplica):
   el paso 3 ya lo restauro y se conserva el del diario, con su seudonimo original.
4. No sube el contador ni inserta en el espejo: devuelve la generacion vigente, sin bloquear el contador.

El resto (bloqueo, ultimo Owner, digest, seudonimizar antes de borrar, `ME013`) es identico.
"""

from __future__ import annotations

import importlib
from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0079_delete_user_reconciling"
down_revision: Union[str, None] = "0078_restore_journal_tombstone"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_RECONCILIATION_NOT_RUNNING = "ME019"
MESSAGE_RECONCILIATION_NOT_RUNNING = (
    "delete_user_account: el modo reconciliacion exige una reconciliacion reclamada (restore_reconciliation.state "
    "<> running) (M25 P4-7)"
)

_SIGNATURE_TWO = "public.delete_user_account(uuid, text)"
_SIGNATURE_THREE = "public.delete_user_account(uuid, text, boolean)"

# `{owner_role}` ya validado con `validate_role_name` antes de interpolarlo. Las llaves literales van dobladas.
_THREE_ARGUMENT_TEMPLATE = """
CREATE OR REPLACE FUNCTION public.delete_user_account(p_user_id uuid, p_pseudonym text, p_reconciling boolean)
RETURNS TABLE (
    result_pseudonym text,
    result_generation bigint,
    result_actor_rows bigint,
    result_target_rows bigint
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    v_role text;
    v_digest bytea;
    v_digest_key_version integer;
    v_tombstone_id uuid := pg_catalog.gen_random_uuid();
    v_deleted_at timestamptz;
    v_instance_id uuid;
    v_generation bigint;
    v_actor_rows bigint;
    v_target_rows bigint;
    v_at timestamptz := pg_catalog.clock_timestamp();
    v_deleted_rows bigint;
    v_current_xid bigint;
    v_reconciliation_state text;
BEGIN
    -- 0. Modo reconciliacion: solo con una reconciliacion reclamada.
    IF p_reconciling THEN
        SELECT r.state INTO v_reconciliation_state FROM public.restore_reconciliation AS r WHERE r.id = 1;
        IF v_reconciliation_state IS DISTINCT FROM 'running' THEN
            RAISE EXCEPTION '{MESSAGE_RECONCILIATION_NOT_RUNNING}' USING ERRCODE = '{SQLSTATE_RECONCILIATION_NOT_RUNNING}';
        END IF;
    END IF;

    -- 1. Bloquea al objetivo.
    SELECT u.role, u.subject_digest, u.digest_key_version
      INTO v_role, v_digest, v_digest_key_version
      FROM public.app_user AS u
     WHERE u.id = p_user_id
       FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION '{MESSAGE_USER_NOT_FOUND}' USING ERRCODE = '{SQLSTATE_USER_NOT_FOUND}';
    END IF;

    -- El FOR UPDATE ha asignado el xid principal; referencia de A2.
    v_current_xid := pg_catalog.pg_current_xact_id()::pg_catalog.text::pg_catalog.int8;

    -- 2. Unico Owner (sin filtrar por status).
    IF v_role = 'owner' AND NOT EXISTS (
        SELECT 1 FROM public.app_user AS o WHERE o.role = 'owner' AND o.id <> p_user_id
    ) THEN
        RAISE EXCEPTION '{MESSAGE_LAST_OWNER}' USING ERRCODE = '{SQLSTATE_LAST_OWNER}';
    END IF;

    -- 3. A2 y N1: la entrada users.delete es de esta transaccion (o de un savepoint suyo). En modo reconciliacion
    -- no hay entrada por identidad (se audita una vez en el paso 8).
    IF NOT p_reconciling AND NOT EXISTS (
        SELECT 1
          FROM public.audit_event AS e
         CROSS JOIN LATERAL (
               SELECT ((e.xmin::pg_catalog.text::pg_catalog.int8 - (v_current_xid & 4294967295) + 2147483648)
                           % 4294967296 + 4294967296) % 4294967296 - 2147483648 AS delta
         ) AS d
         WHERE e.action = 'users.delete'
           AND e.target_user_id = p_user_id
           AND e.outcome = 'succeeded'
           AND CASE
                   WHEN d.delta >= 0
                       THEN pg_catalog.pg_xact_status(
                           (v_current_xid + d.delta)::pg_catalog.text::pg_catalog.xid8
                       )
               END = 'in progress'
           AND (
               (e.actor_kind = 'user' AND e.actor_user_id IS NOT NULL AND e.actor_session_id IS NOT NULL)
               OR (e.actor_kind = 'system' AND session_user = '{owner_role}')
           )
    ) THEN
        RAISE EXCEPTION '{MESSAGE_AUDIT_ENTRY_MISSING}' USING ERRCODE = '{SQLSTATE_AUDIT_ENTRY_MISSING}';
    END IF;

    -- 4. El digest se lee de app_user, nunca llega por parametro.
    IF v_digest IS NULL OR v_digest_key_version IS NULL THEN
        RAISE EXCEPTION '{MESSAGE_DIGEST_MISSING}' USING ERRCODE = '{SQLSTATE_DIGEST_MISSING}';
    END IF;

    -- 5. Tombstone. Normal: nuevo, y falla si ya existe. Reconciliacion: el del diario ya esta restaurado y se
    -- conserva (con su seudonimo original); si por lo que fuera no estuviera, se inserta.
    IF p_reconciling THEN
        INSERT INTO public.user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at)
        VALUES (v_tombstone_id, v_digest, v_digest_key_version, p_pseudonym, pg_catalog.now())
        ON CONFLICT (subject_digest) DO NOTHING;
    ELSE
        IF EXISTS (SELECT 1 FROM public.user_tombstone AS t WHERE t.subject_digest = v_digest) THEN
            RAISE EXCEPTION '{MESSAGE_TOMBSTONE_EXISTS}' USING ERRCODE = '{SQLSTATE_TOMBSTONE_EXISTS}';
        END IF;
        INSERT INTO public.user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at)
        VALUES (v_tombstone_id, v_digest, v_digest_key_version, p_pseudonym, pg_catalog.now())
        RETURNING deleted_at INTO v_deleted_at;
    END IF;

    -- 6. Seudonimiza la auditoria del objetivo (dos sentencias: cada regla es una transicion del disparador).
    UPDATE public.audit_event
       SET actor_user_id = NULL, actor_display_name = NULL, actor_session_id = NULL,
           actor_pseudonym = p_pseudonym
     WHERE actor_user_id = p_user_id;
    GET DIAGNOSTICS v_actor_rows = ROW_COUNT;
    UPDATE public.audit_event
       SET target_user_id = NULL, target_display_name = NULL, target_pseudonym = p_pseudonym,
           reason = NULL, reason_redacted = true
     WHERE target_user_id = p_user_id;
    GET DIAGNOSTICS v_target_rows = ROW_COUNT;

    -- 7. Borra al usuario: si queda estado privado que lo referencia, falla todo.
    DELETE FROM public.app_user WHERE id = p_user_id;
    GET DIAGNOSTICS v_deleted_rows = ROW_COUNT;
    IF v_deleted_rows <> 1 THEN
        RAISE EXCEPTION '{MESSAGE_DELETE_COUNT}' USING ERRCODE = '{SQLSTATE_DELETE_COUNT}';
    END IF;

    -- 8. Espejo del diario, contador bloqueado el ULTIMO (N5). En reconciliacion el borrado ya esta en el diario:
    -- ni se sube el contador ni se inserta nada, solo se lee la generacion vigente.
    IF p_reconciling THEN
        SELECT s.journal_generation INTO v_generation FROM public.security_journal_state AS s;
        IF NOT FOUND THEN
            RAISE EXCEPTION '{MESSAGE_JOURNAL_STATE_MISSING}' USING ERRCODE = '{SQLSTATE_JOURNAL_STATE_MISSING}';
        END IF;
        RETURN QUERY SELECT p_pseudonym, v_generation, v_actor_rows, v_target_rows;
        RETURN;
    END IF;
    SELECT s.instance_id, s.journal_generation
      INTO v_instance_id, v_generation
      FROM public.security_journal_state AS s
       FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION '{MESSAGE_JOURNAL_STATE_MISSING}' USING ERRCODE = '{SQLSTATE_JOURNAL_STATE_MISSING}';
    END IF;
    IF v_generation = 0 THEN
        -- H4: el diario aun no tiene arranque; sin sujeto y payload vacio.
        v_generation := v_generation + 1;
        UPDATE public.security_journal_state SET journal_generation = v_generation;
        INSERT INTO public.security_journal_entry
            (generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at)
        VALUES (v_generation, 'journal_initialized', NULL, NULL, NULL, '{{}}'::pg_catalog.jsonb, v_at);
    END IF;
    v_generation := v_generation + 1;
    UPDATE public.security_journal_state SET journal_generation = v_generation;
    INSERT INTO public.security_journal_entry
        (generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at)
    VALUES (
        v_generation, 'user_deleted', v_digest, v_digest_key_version, v_tombstone_id,
        pg_catalog.jsonb_build_object(
            'tombstone', pg_catalog.jsonb_build_object(
                'id', v_tombstone_id::pg_catalog.text,
                'subject_digest', pg_catalog.encode(v_digest, 'hex'),
                'digest_key_version', v_digest_key_version,
                'pseudonym', p_pseudonym,
                'deleted_at', pg_catalog.to_char(
                    v_deleted_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                )
            )
        ),
        v_at
    );

    -- 9.
    RETURN QUERY SELECT p_pseudonym, v_generation, v_actor_rows, v_target_rows;
END;
$body$
"""

# Envoltorio: misma firma y mismo comportamiento que la 0064. `CREATE OR REPLACE` conserva propietario y permisos.
_TWO_ARGUMENT_WRAPPER_SQL = """
CREATE OR REPLACE FUNCTION public.delete_user_account(p_user_id uuid, p_pseudonym text)
RETURNS TABLE (
    result_pseudonym text,
    result_generation bigint,
    result_actor_rows bigint,
    result_target_rows bigint
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    RETURN QUERY
    SELECT r.result_pseudonym, r.result_generation, r.result_actor_rows, r.result_target_rows
      FROM public.delete_user_account(p_user_id, p_pseudonym, false) AS r;
END;
$body$
"""


def _previous() -> object:
    # El nombre del modulo empieza por un digito: no se puede escribir en un `import`.
    return importlib.import_module("melora.migrations.versions.0064_delete_user_account")


def _owner_role() -> str:
    owner_role = validate_role_name(load_settings().db_owner.user)
    if "$" in owner_role:
        # Se interpola dentro del cuerpo `$body$`: `x$body$` lo cerraria (mismo guarda que la 0064).
        raise ValueError("0079: el rol de consola no puede contener '$' (se interpola en un cuerpo $body$)")
    return owner_role


def upgrade() -> None:
    previous = _previous()
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(
        _THREE_ARGUMENT_TEMPLATE.format(
            owner_role=_owner_role(),
            MESSAGE_RECONCILIATION_NOT_RUNNING=MESSAGE_RECONCILIATION_NOT_RUNNING,
            SQLSTATE_RECONCILIATION_NOT_RUNNING=SQLSTATE_RECONCILIATION_NOT_RUNNING,
            MESSAGE_USER_NOT_FOUND=previous.MESSAGE_USER_NOT_FOUND,
            SQLSTATE_USER_NOT_FOUND=previous.SQLSTATE_USER_NOT_FOUND,
            MESSAGE_LAST_OWNER=previous.MESSAGE_LAST_OWNER,
            SQLSTATE_LAST_OWNER=previous.SQLSTATE_LAST_OWNER,
            MESSAGE_AUDIT_ENTRY_MISSING=previous.MESSAGE_AUDIT_ENTRY_MISSING,
            SQLSTATE_AUDIT_ENTRY_MISSING=previous.SQLSTATE_AUDIT_ENTRY_MISSING,
            MESSAGE_DIGEST_MISSING=previous.MESSAGE_DIGEST_MISSING,
            SQLSTATE_DIGEST_MISSING=previous.SQLSTATE_DIGEST_MISSING,
            MESSAGE_TOMBSTONE_EXISTS=previous.MESSAGE_TOMBSTONE_EXISTS,
            SQLSTATE_TOMBSTONE_EXISTS=previous.SQLSTATE_TOMBSTONE_EXISTS,
            MESSAGE_JOURNAL_STATE_MISSING=previous.MESSAGE_JOURNAL_STATE_MISSING,
            SQLSTATE_JOURNAL_STATE_MISSING=previous.SQLSTATE_JOURNAL_STATE_MISSING,
            MESSAGE_DELETE_COUNT=previous.MESSAGE_DELETE_COUNT,
            SQLSTATE_DELETE_COUNT=previous.SQLSTATE_DELETE_COUNT,
        )
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE_THREE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_SIGNATURE_THREE} TO "{app_role}"')
    op.execute(_TWO_ARGUMENT_WRAPPER_SQL)


def downgrade() -> None:
    # Deja la de dos argumentos exactamente como la creo la 0064 (cuerpo, propietario y permisos).
    previous = _previous()
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f"DROP FUNCTION {_SIGNATURE_TWO}")
    op.execute(f"DROP FUNCTION {_SIGNATURE_THREE}")
    op.execute(previous._function_sql(_owner_role()))
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE_TWO} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_SIGNATURE_TWO} TO "{app_role}"')
