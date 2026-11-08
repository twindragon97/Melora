"""`delete_user_account`: borrar un usuario desde la API atando seudonimizar a borrar (M24a-5 S1a, ADR-0039 §1).

Revision ID: 0064_delete_user_account
Revises: 0063_credential_reset
Create Date: 2026-11-08

`melora_app` no puede insertar tombstones ni seudonimizar auditoria por su cuenta (m5b §12.1, I1). Esta funcion
`SECURITY DEFINER`, propiedad de `melora_owner`, le da la unica via: seudonimizar y borrar la fila del usuario
ocurren en la misma llamada, y si el `DELETE` de `app_user` falla no queda nadie vivo seudonimizado.

### Pasos (los del ADR)

1 bloquea `public.app_user` del objetivo (`FOR UPDATE`); 2 rechaza al unico Owner (cuenta Owners sin filtrar por
`status`, como `user_deletion.py`); 3 exige la entrada `users.delete` (A2, abajo); 4 lee el digest de `app_user`
(H1: nunca llega por parametro; falla si es NULL); 5 inserta el tombstone y FALLA si ya hay uno con ese digest (no
reutiliza: `obtain_tombstone` si lo hace, esta funcion no); 6 seudonimiza `audit_event` (actor y objetivo, dos
`UPDATE`); 7 borra `app_user`; 8 incrementa el contador del diario e inserta el espejo, bloqueando el contador
**el ultimo** (N5); 9 devuelve seudonimo, generacion y recuentos. El estado privado lo borra Python antes.

### A2: como se sabe que la entrada `users.delete` es de ESTA transaccion

Una fila de `audit_event` solo la ve esta sesion si esta confirmada o si la escribio esta misma transaccion (o una
de sus subtransacciones, un `SAVEPOINT`). Las filas de otras transacciones aun en curso son invisibles. Por tanto,
una fila **visible** cuyo `xmin` pertenece a una transaccion **en curso** solo puede ser nuestra. El criterio es
`pg_xact_status(xid8 del xmin) = 'in progress'`.

El `xmin` es un xid de 32 bits y `pg_xact_status` pide un xid8 (64 bits), asi que el xid8 se reconstruye por
DISTANCIA CON SIGNO (modulo 2^32, en bigint) respecto al xid principal de la transaccion, guardado en
`v_current_xid` tras el `FOR UPDATE` del paso 1 (que asigna el xid). No se usa `age()`: se mide contra un valor que
PostgreSQL fija la primera vez que se llama a `age()` en la transaccion, y si entonces aun no hay xid asignado
guarda el siguiente xid libre; un llamante que hiciera `SELECT age(...)` antes de escribir desplazaria la
reconstruccion. `delta` es positivo si la fila es mas nueva que nuestro xid: las filas nuestras tienen `delta = 0`
(la escribio la principal) o `delta > 0` (una subtransaccion posterior, con xid MAYOR). Solo con `delta >= 0` se
calcula `xid8 = v_current_xid + delta`, exacto para |delta| < 2^31. La guarda va en un `CASE` (un `AND` no
garantiza el orden de evaluacion) para que `pg_xact_status` nunca reciba un valor anterior al nuestro, que da
«in the future». No hay referencia de snapshot ni epocas.
La seguridad descansa en `pg_xact_status(...) = 'in progress'`, no en el signo: una fila de otra transaccion que
empezo despues que la nuestra y ya confirmo es visible en READ COMMITTED, tiene una distancia «mas nueva» y se
rechaza porque su estado es 'committed'.
Riesgo residual: la ambiguedad inherente a 32 bits tras mas de 2^31 transacciones. Una fila antigua cuyos bits
bajos coincidan con un xid vivo podria aceptarse o dar error. No es practico y esta dentro del mismo limite de
confianza: `melora_app` ya puede escribir (y confirmar) su propia entrada `users.delete`.

- Transaccion principal: `xmin` = xid principal, en curso hasta el commit -> 'in progress'.
- Savepoint: la fila lleva como `xmin` el xid de la subtransaccion, que `TransactionIdIsInProgress` considera en
  curso mientras viva la principal (tanto tras `RELEASE` como sin el). Comparar `xmin = pg_current_xact_id()` NO
  cubre este caso, por eso no se usa. Una subtransaccion revertida (`ROLLBACK TO`) deja la fila invisible.
- Entrada de otra transaccion ya confirmada: su `xmin` esta 'committed' -> rechazada. Una `xmin` congelada
  Una fila congelada desde PG 9.4 conserva su `xmin` original (el congelado se marca en los bits de informacion
  de la tupla), asi que se trata como cualquier otra: su xid esta confirmado, o es tan antiguo que
  `pg_xact_status` da NULL; en ningun caso 'in progress' -> rechazada, no por una regla especial.

No es una heuristica de reloj (`transaction_timestamp()`): no depende de relojes ni de que dos transacciones
empiecen en el mismo instante.

### N1: actor `system`

Una entrada `user` exige `actor_user_id` Y `actor_session_id` no nulos (sin ello `melora_app` insertaria una
entrada `user` sin actor y se saltaria N1), y toda entrada debe tener `outcome = 'succeeded'` (C4). Solo se admite
`system` si `session_user` es el rol de consola (`melora_owner`, por `load_settings`). `session_user` es el
rol de la conexion y no cambia dentro de una funcion `SECURITY DEFINER` (`current_user` si). Cualquier otro llamante
exige `actor_kind = 'user'`. Lista de permitidos: un rol nuevo con `EXECUTE` no hereda la excepcion.

### `search_path` y TEMPORARY (A1)

`SET search_path = pg_catalog, pg_temp` y todo calificado `public.`: con `public` en la ruta, `melora_app` podia
sombrear `app_user` con una tabla temporal y la funcion habria seudonimizado a un vivo. Ademas
`REVOKE TEMPORARY ON DATABASE ... FROM PUBLIC`. Los dos usos de tablas temporales que hay (`tests/concurrency/
conftest.py:649`, `tests/integration/test_external_album_save.py:113`) abren la conexion como `melora_owner`.

### Espejo del diario (paso 8)

Produce la misma fila que `security_journal.writer.stage`: bloquea el contador, si `journal_generation = 0`
inserta antes `journal_initialized` (H4: sin sujeto, payload `{}`), y luego `user_deleted` con `tombstone_id` y
digest y version copiados del tombstone. Segundo escritor del espejo, admitido de forma nombrada en
`tests/architecture/test_security_journal_single_writer.py`.

Payload `user_deleted` (ADR-0004 §8.2, copia de `user_tombstone`; sin user_id, nombre, email ni secretos, D-88):
`{"tombstone": {"id": <uuid>, "subject_digest": <hex>, "digest_key_version": <n>, "pseudonym":
"deleted-user:...", "deleted_at": "AAAA-MM-DDTHH:MM:SS.ffffffZ" (UTC)}}`.

### Codigos de error estables (clase `ME`, tras `ME001..ME006` de 0055/0057)

Constantes de modulo; las pruebas de integracion las importan.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0064_delete_user_account"
down_revision: Union[str, None] = "0063_credential_reset"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_USER_NOT_FOUND = "ME007"
SQLSTATE_LAST_OWNER = "ME008"
SQLSTATE_AUDIT_ENTRY_MISSING = "ME009"
SQLSTATE_DIGEST_MISSING = "ME010"
SQLSTATE_TOMBSTONE_EXISTS = "ME011"
SQLSTATE_JOURNAL_STATE_MISSING = "ME012"
SQLSTATE_DELETE_COUNT = "ME013"

MESSAGE_USER_NOT_FOUND = "delete_user_account: el usuario no existe (M24a)"
MESSAGE_LAST_OWNER = "delete_user_account: es el ultimo Owner (M24a)"
MESSAGE_AUDIT_ENTRY_MISSING = (
    "delete_user_account: falta la entrada users.delete de esta transaccion para ese objetivo (M24a A2/N1)"
)
MESSAGE_DIGEST_MISSING = "delete_user_account: el usuario no tiene subject_digest (M24a H1)"
MESSAGE_TOMBSTONE_EXISTS = "delete_user_account: ya existe un tombstone con ese subject_digest (M24a H1)"
MESSAGE_JOURNAL_STATE_MISSING = "delete_user_account: falta la fila security_journal_state (M24a)"
MESSAGE_DELETE_COUNT = "delete_user_account: el DELETE de app_user no borro exactamente una fila (M24a)"

_FUNCTION_SIGNATURE = "public.delete_user_account(uuid, text)"

# `{owner_role}` ya validado con `validate_role_name` antes de interpolarlo.
_FUNCTION_TEMPLATE = """
CREATE FUNCTION public.delete_user_account(p_user_id uuid, p_pseudonym text)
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
BEGIN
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

    -- 3. A2 y N1: la entrada users.delete es de esta transaccion (o de un savepoint suyo).
    IF NOT EXISTS (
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

    -- 5. Tombstone nuevo: falla si ya existe (sin ON CONFLICT).
    IF EXISTS (SELECT 1 FROM public.user_tombstone AS t WHERE t.subject_digest = v_digest) THEN
        RAISE EXCEPTION '{MESSAGE_TOMBSTONE_EXISTS}' USING ERRCODE = '{SQLSTATE_TOMBSTONE_EXISTS}';
    END IF;
    INSERT INTO public.user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at)
    VALUES (v_tombstone_id, v_digest, v_digest_key_version, p_pseudonym, pg_catalog.now())
    RETURNING deleted_at INTO v_deleted_at;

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

    -- 8. Espejo del diario, contador bloqueado el ULTIMO (N5).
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


def _function_sql(owner_role: str) -> str:
    return _FUNCTION_TEMPLATE.format(
        owner_role=owner_role,
        MESSAGE_USER_NOT_FOUND=MESSAGE_USER_NOT_FOUND,
        SQLSTATE_USER_NOT_FOUND=SQLSTATE_USER_NOT_FOUND,
        MESSAGE_LAST_OWNER=MESSAGE_LAST_OWNER,
        SQLSTATE_LAST_OWNER=SQLSTATE_LAST_OWNER,
        MESSAGE_AUDIT_ENTRY_MISSING=MESSAGE_AUDIT_ENTRY_MISSING,
        SQLSTATE_AUDIT_ENTRY_MISSING=SQLSTATE_AUDIT_ENTRY_MISSING,
        MESSAGE_DIGEST_MISSING=MESSAGE_DIGEST_MISSING,
        SQLSTATE_DIGEST_MISSING=SQLSTATE_DIGEST_MISSING,
        MESSAGE_TOMBSTONE_EXISTS=MESSAGE_TOMBSTONE_EXISTS,
        SQLSTATE_TOMBSTONE_EXISTS=SQLSTATE_TOMBSTONE_EXISTS,
        MESSAGE_JOURNAL_STATE_MISSING=MESSAGE_JOURNAL_STATE_MISSING,
        SQLSTATE_JOURNAL_STATE_MISSING=SQLSTATE_JOURNAL_STATE_MISSING,
        MESSAGE_DELETE_COUNT=MESSAGE_DELETE_COUNT,
        SQLSTATE_DELETE_COUNT=SQLSTATE_DELETE_COUNT,
    )


_REVOKE_TEMPORARY = (
    "DO $$ BEGIN EXECUTE pg_catalog.format("
    "'REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', pg_catalog.current_database()); END $$"
)
_GRANT_TEMPORARY = (
    "DO $$ BEGIN EXECUTE pg_catalog.format("
    "'GRANT TEMPORARY ON DATABASE %I TO PUBLIC', pg_catalog.current_database()); END $$"
)


def upgrade() -> None:
    settings = load_settings()
    owner_role = validate_role_name(settings.db_owner.user)
    if "$" in owner_role:
        # `validate_role_name` admite `$`, y el nombre se interpola dentro del cuerpo `$body$`: `x$body$` lo cerraria.
        raise ValueError("0064: el rol de consola no puede contener '$' (se interpola en un cuerpo $body$)")
    app_role = validate_role_name(settings.db_app.user)
    op.execute(_function_sql(owner_role))
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')
    op.execute(_REVOKE_TEMPORARY)


def downgrade() -> None:
    # `GRANT TEMPORARY ... TO PUBLIC` restaura el valor por defecto de PostgreSQL sin mirar el estado previo a la
    # 0064 (riesgo aceptado).
    op.execute(_GRANT_TEMPORARY)
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
