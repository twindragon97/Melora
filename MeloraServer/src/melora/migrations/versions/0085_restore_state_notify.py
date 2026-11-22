"""Disparador `NOTIFY` sobre `restore_reconciliation.state` (M25 P4, defensa `LISTEN` de ADR-0010 3.3.1).

Revision ID: 0085_restore_state_notify
Revises: 0084_worker_gate_grants

### Para que sirve

ADR-0010 3.3.1: los procesos `api` en servicio escuchan con `LISTEN` los cambios de `restore_reconciliation`; si el
estado deja de ser `idle` (otra replica detecto una restauracion al arrancar), dejan de aceptar peticiones y
terminan. Esta migracion es la mitad que emite: cuando `state` cambia, la base hace `NOTIFY` en el canal
`restore_reconciliation_state`.

### La correccion NUNCA depende de esto

Es una defensa de baja latencia, no la garantia. `NOTIFY` no se entrega a quien no esta escuchando en ese momento
(escuchador caido, reconectando, arrancando) y se pierde si la conexion se corta. Perder una notificacion **no**
puede dejar a `api` sirviendo con la compuerta cerrada: la garantia real es la comprobacion de la compuerta al
arrancar (`_require_open_restore_gate` y la fase de preparacion). Mismo criterio que la cola del worker en
ADR-0010: la correccion nunca depende de `NOTIFY`.

### Carga util minima

La carga es **solo el estado nuevo** -- `idle`, `pending`, `running` o `failed`, el conjunto cerrado que fija
`ck_restore_reconciliation_state` en la 0077 y nada mas --, que es lo unico que el escuchador
necesita. Nada de `user_id`, digests, seudonimos, instante de reclamacion ni codigo de error: el canal lo puede
escuchar cualquier conexion con `LISTEN` y no debe filtrar nada personal ni operativo.

### Disciplina de la funcion

Como las de 0078-0080: `search_path` fijado (`pg_catalog, pg_temp`), todo calificado con `public.`/`pg_catalog.`,
sin ramas por rol. No es `SECURITY DEFINER`: `pg_notify` lo puede llamar cualquiera y el disparador se ejecuta con
los privilegios de quien hace el `UPDATE`. `LISTEN` no exige privilegio de tabla, asi que **no se concede nada**.

Reaplicable (la autorreparacion reaplica la cabeza): `CREATE OR REPLACE` y `DROP TRIGGER IF EXISTS` antes de crear.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0085_restore_state_notify"
down_revision: Union[str, None] = "0084_worker_gate_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NOTIFY_CHANNEL = "restore_reconciliation_state"

_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION public.restore_reconciliation_notify_state()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    PERFORM pg_catalog.pg_notify('{NOTIFY_CHANNEL}', NEW.state);
    RETURN NEW;
END
$body$
"""

_TRIGGER_SQL = """
CREATE TRIGGER restore_reconciliation_notify_state
AFTER UPDATE OF state ON public.restore_reconciliation
FOR EACH ROW
WHEN (OLD.state IS DISTINCT FROM NEW.state)
EXECUTE FUNCTION public.restore_reconciliation_notify_state()
"""


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS restore_reconciliation_notify_state ON public.restore_reconciliation")
    op.execute(_TRIGGER_SQL)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS restore_reconciliation_notify_state ON public.restore_reconciliation")
    op.execute("DROP FUNCTION IF EXISTS public.restore_reconciliation_notify_state()")
