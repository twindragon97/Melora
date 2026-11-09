"""M24c-1b S2a: aviso `melora_scheduler` cuando cambia el planificador de descargas.

Revision ID: 0066_scheduler_notify
Revises: 0065_user_delete_grants

`docs/specifications/m24c-downloads.md` 1.2. El freno lo escribe la funcion de reclamacion del worker (0036/0037,
`SECURITY DEFINER`) y la pausa/paralelismo los escribe la API; un disparador sobre la fila cubre a los dos escritores.

- Sin carga util (como `melora_downloads`): `LISTEN` no tiene control de privilegios, el aviso solo dispara una relectura.
- El `WHEN` solo mira las cinco columnas que ve un administrador. Excluye `next_start_not_before` y los contadores del
  freno que la reclamacion escribe en cada vuelta; sin el filtro, cada reclamacion avisaria.
- La funcion no es `SECURITY DEFINER`: `pg_notify` no pide privilegios. Se crea con el rol que ejecuta las migraciones
  (el dueño, como las demas funciones de disparador) y se le quita `EXECUTE` a PUBLIC.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0066_scheduler_notify"
down_revision: Union[str, None] = "0065_user_delete_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FUNCTION = "public.melora_scheduler_notify()"
_TRIGGER = "tr_acquisition_scheduler_notify"

# Columnas que disparan el aviso; la prueba de arquitectura exige que el WHEN las nombre todas y solo ellas.
_NOTIFY_COLUMNS = (
    "admin_paused_at",
    "max_parallel_jobs",
    "brake_level",
    "brake_until",
    "brake_reason",
)

_FUNCTION_SQL = """
CREATE FUNCTION public.melora_scheduler_notify() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    PERFORM pg_catalog.pg_notify('melora_scheduler', '');
    RETURN NULL;
END;
$body$
"""


def _when_clause() -> str:
    return " OR ".join(f"OLD.{column} IS DISTINCT FROM NEW.{column}" for column in _NOTIFY_COLUMNS)


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION} FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER {_TRIGGER} AFTER UPDATE ON public.acquisition_scheduler "
        f"FOR EACH ROW WHEN ({_when_clause()}) EXECUTE FUNCTION {_FUNCTION}"
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER {_TRIGGER} ON public.acquisition_scheduler")
    op.execute(f"DROP FUNCTION {_FUNCTION}")
