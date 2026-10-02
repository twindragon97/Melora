"""Escritor y purga de la auditoría: lo que el esquema de `0007` no podía dar.

Revision ID: 0008_audit_purge
Revises: 0007_audit
Create Date: 2026-10-02

`docs/specifications/m5b-security-foundations.md` pasos 3 y 6; ADR-0006 §13.1
y §13.5; ADR-0004 §7.1. Tres cosas, todas consecuencia de una restricción que
`0007` dejó dicha: `melora_worker` tiene `INSERT` y `DELETE` sobre
`audit_event` y **ningún `SELECT`**.

### La purga lee sin `SELECT`: una función `SECURITY DEFINER`

Un `DELETE ... WHERE` necesita leer las columnas que filtra, así que como
`melora_worker` no se puede escribir ni una sola sentencia de purga. Ampliar el
`GRANT` del worker con `SELECT` habría resuelto el problema y lo habría
estropeado todo: el worker pasaría a poder leer **toda** la auditoría, que
solo debe leer quien tiene `audit.read`. En su lugar, `audit_purge_expired_batch`
es propiedad de `melora_owner` y se ejecuta con sus privilegios (el mismo
patrón de `audit_retention_days()` en `0007`). El worker recibe `EXECUTE`
sobre ella y nada más: no ve ninguna fila, solo recibe el número de las que se
borraron y el intervalo de fechas que cubrían, que es exactamente lo que la
entrada `audit.retention.purged` necesita y nada que identifique a nadie.

La función **no** sustituye al disparador de borrado de `0007`: el `DELETE`
sigue pasando por él, así que una purga defectuosa que intentara borrar una
entrada no caducada fallaría en la base de datos, no la borraría. Repite su
condición de caducidad porque necesita *elegir* filas, no solo aceptarlas; si
las dos divergieran, el disparador gana y la purga falla en vez de borrar de
más.

Dos decisiones más, que el ADR no cierra:

- **Salta las filas bloqueadas** (`FOR UPDATE SKIP LOCKED`): dos purgas
  concurrentes no se esperan ni cuentan dos veces la misma fila.
- **No borra `audit.started`.** §13.5 dice "borra las entradas vencidas", y esa
  entrada también vence a los 730 días. Pero es la que dice *desde cuándo hay
  rastro*; si la purga se la llevara, el diario volvería a empezar sin marca
  y, peor, el escritor escribiría otra `audit.started` en el siguiente uso,
  afirmando un comienzo que no es el real. Es una sola fila por instancia.

### `audit.started`: una función y un índice

`audit_ensure_started()` inserta la entrada si no existe, y un índice único
parcial garantiza **en la base de datos** que no puede haber dos aunque dos
procesos arranquen a la vez (el segundo `INSERT` espera al primero y luego no
hace nada, por `ON CONFLICT DO NOTHING`). El índice, y no solo la clave
primaria del id fijo de la entrada, porque una aplicación comprometida podría
insertar *otra* `audit.started` con un id cualquiera. Es `SECURITY DEFINER` porque el
worker, que también escribe auditoría (la purga), no puede hacer el
`SELECT ... WHERE NOT EXISTS` que haría falta sin ella.

### Valores por defecto de `occurred_at` y `retention_days_at_insert`

El disparador `trg_audit_event_stamp_on_insert` de `0007` sella los dos
valores para `melora_app` y `melora_worker`, pero **exime al propietario**, y
`melora api` crea usuarios con `melora_owner` (`melora create-user`) y ejecuta
`audit_ensure_started()` con sus privilegios. Como las columnas son `NOT NULL`
y no tenían valor por defecto, un `INSERT` del propietario que no los enviara
fallaba, y uno que los enviara tenía que conocer el ajuste de retención vigente.
Con `DEFAULT now()` y `DEFAULT audit_retention_days()` el escritor no envía
ninguno de los dos para ningún rol, que es lo que `0007` pide, y el
disparador sigue sobrescribiéndolos para los roles de la aplicación (un
`DEFAULT` no se puede imponer: lo que sí se puede imponer es el disparador).

### Un defecto de `0007` que esta migración corrige

`audit_event_stamp_on_insert()` resolvía `'audit_event'::regclass` **sin
calificar**. Dentro de una función con `SET search_path = pg_catalog, pg_temp`
(que es lo que debe llevar toda `SECURITY DEFINER`, como `audit_ensure_started()`),
el `search_path` del disparador es ese y `audit_event` no se encuentra: el
`INSERT` fallaba con «relation "audit_event" does not exist». No se vio en
`0007` porque ningún escritor insertaba desde una función; lo destapó este
encargo. Se reemplaza con `public.audit_event`, sin cambiar nada más de su
comportamiento.

### Permisos

`audit_ensure_started()`: `melora_app` y `melora_worker`.
`audit_purge_expired_batch(integer)`: solo `melora_worker`. Ningún privilegio de
tabla cambia.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0008_audit_purge"
down_revision: Union[str, None] = "0007_audit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Debe coincidir con `melora.audit.entry.AuditAction.AUDIT_STARTED`. Una
# migración no importa del código de la aplicación: el esquema que describe
# tiene que seguir siendo el mismo aunque el código cambie.
_STARTED_ACTION = "audit.started"

# Id fijo: la lectura ordena por `(occurred_at, id)` y `now()` es el inicio de
# la transaccion, asi que `audit.started` y la primera entrada que la provoca
# comparten `occurred_at`. Con un id aleatorio, el desempate podia listar la
# entrada *antes* del principio del diario. El uuid nulo ordena el primero.
_STARTED_ID = "00000000-0000-0000-0000-000000000000"

# El cuerpo es el de `0007`, con una sola diferencia: `{audit_event}`. Se usa
# para el `upgrade` (calificado) y para el `downgrade` (como estaba).
_STAMP_FUNCTION_TEMPLATE = """
CREATE OR REPLACE FUNCTION public.audit_event_stamp_on_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    -- El propietario del esquema queda fuera (ADR-0006 13.6; ver 0007).
    IF pg_catalog.pg_get_userbyid(
           (SELECT relowner FROM pg_class
             WHERE oid = '{audit_event}'::regclass)
       ) = current_user THEN
        RETURN NEW;
    END IF;
    NEW.occurred_at := now();
    NEW.retention_days_at_insert := public.audit_retention_days();
    RETURN NEW;
END;
$$;
"""

_ENSURE_STARTED_FUNCTION = f"""
CREATE FUNCTION audit_ensure_started() RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
    INSERT INTO public.audit_event (id, action, outcome, actor_kind, change_summary)
    SELECT '{_STARTED_ID}'::uuid, '{_STARTED_ACTION}', 'succeeded', 'system', '{{}}'::jsonb
    WHERE NOT EXISTS (
        SELECT 1 FROM public.audit_event WHERE action = '{_STARTED_ACTION}'
    )
    ON CONFLICT DO NOTHING
$body$
"""

_PURGE_BATCH_FUNCTION = f"""
CREATE FUNCTION audit_purge_expired_batch(batch_size integer)
RETURNS TABLE (
    deleted_count bigint,
    oldest_occurred_at timestamptz,
    newest_occurred_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF batch_size IS NULL OR batch_size < 1 THEN
        RAISE EXCEPTION 'batch_size debe ser un entero positivo'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;

    RETURN QUERY
    WITH expired AS (
        SELECT e.id
        FROM public.audit_event e
        WHERE e.action <> '{_STARTED_ACTION}'
          AND now() > e.occurred_at + (
              greatest(e.retention_days_at_insert, public.audit_retention_days())
              * 24 * interval '1 hour'
          )
        ORDER BY e.occurred_at, e.id
        LIMIT batch_size
        FOR UPDATE SKIP LOCKED
    ),
    deleted AS (
        DELETE FROM public.audit_event d
        USING expired x
        WHERE d.id = x.id
        RETURNING d.occurred_at
    )
    SELECT count(*), min(deleted.occurred_at), max(deleted.occurred_at) FROM deleted;
END;
$body$
"""


def upgrade() -> None:
    op.execute(_STAMP_FUNCTION_TEMPLATE.format(audit_event="public.audit_event"))
    op.execute("ALTER TABLE audit_event ALTER COLUMN occurred_at SET DEFAULT now()")
    op.execute(
        "ALTER TABLE audit_event ALTER COLUMN retention_days_at_insert "
        "SET DEFAULT public.audit_retention_days()"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_audit_event_single_started ON audit_event (action) "
        f"WHERE action = '{_STARTED_ACTION}'"
    )

    op.execute(_ENSURE_STARTED_FUNCTION)
    op.execute(_PURGE_BATCH_FUNCTION)

    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    op.execute("REVOKE ALL ON FUNCTION audit_ensure_started() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION audit_purge_expired_batch(integer) FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION audit_ensure_started() TO "{app_role}", "{worker_role}"')
    op.execute(f'GRANT EXECUTE ON FUNCTION audit_purge_expired_batch(integer) TO "{worker_role}"')


def downgrade() -> None:
    op.execute("DROP FUNCTION audit_purge_expired_batch(integer)")
    op.execute("DROP FUNCTION audit_ensure_started()")
    op.execute("DROP INDEX ux_audit_event_single_started")
    op.execute("ALTER TABLE audit_event ALTER COLUMN retention_days_at_insert DROP DEFAULT")
    op.execute("ALTER TABLE audit_event ALTER COLUMN occurred_at DROP DEFAULT")
    op.execute(_STAMP_FUNCTION_TEMPLATE.format(audit_event="audit_event"))
