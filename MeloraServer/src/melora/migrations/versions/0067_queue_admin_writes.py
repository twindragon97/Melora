"""M24c-2 S3a: escrituras de administracion sobre el planificador de descargas (pausa y paralelismo).

Revision ID: 0067_queue_admin_writes
Revises: 0066_scheduler_notify

`docs/specifications/m24c-downloads.md` 2.2 (pausa) y 3.2 (paralelismo), fusionadas en un solo fichero (D-345).

- `admin_paused_by` es el actor administrativo que pauso la cola. Es una columna y no la ultima entrada de auditoria
  porque la retencion de auditoria la configura el admin y puede purgar la entrada mientras la cola sigue en pausa.
- SIN clave foranea hacia `app_user`: con FK, la regla de `server.md` obliga a meter `acquisition_scheduler` en el
  `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`, y eso vaciaria la fila singleton de la que depende la
  reclamacion. El nombre se resuelve con `LEFT JOIN app_user`; un uuid huerfano se pinta como cuenta borrada.
- El `UPDATE` de recorte va antes del nuevo CHECK `BETWEEN 1 AND 4`: una fila con mas de 4 lo violaria al anadirlo.
- El `GRANT` es por columna y solo de las tres que escribe la API. No incluye `admin_priority` ni `brake_*` (el freno
  lo escribe la funcion de reclamacion del worker, definer).
- El disparador de 0066 no se toca: `admin_paused_by` cambia siempre a la vez que `admin_paused_at`.
- `downgrade` no deshace el recorte de `max_parallel_jobs`: el valor anterior se perdio y no se puede reconstruir.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0067_queue_admin_writes"
down_revision: Union[str, None] = "0066_scheduler_notify"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "public.acquisition_scheduler"
_PARALLEL_CHECK = "ck_acquisition_scheduler_max_parallel_jobs"
_PAUSED_BY_CHECK = "ck_acquisition_scheduler_paused_by"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {_TABLE} ADD COLUMN admin_paused_by uuid NULL")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_PAUSED_BY_CHECK} "
        "CHECK (admin_paused_by IS NULL OR admin_paused_at IS NOT NULL)"
    )
    op.execute(f"UPDATE {_TABLE} SET max_parallel_jobs = 4 WHERE max_parallel_jobs > 4")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_PARALLEL_CHECK}")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_PARALLEL_CHECK} CHECK (max_parallel_jobs BETWEEN 1 AND 4)"
    )
    op.execute(f"GRANT UPDATE (admin_paused_at, admin_paused_by, max_parallel_jobs) ON {_TABLE} TO melora_app")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (admin_paused_at, admin_paused_by, max_parallel_jobs) ON {_TABLE} FROM melora_app")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_PARALLEL_CHECK}")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_PARALLEL_CHECK} CHECK (max_parallel_jobs >= 1)")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_PAUSED_BY_CHECK}")
    op.execute(f"ALTER TABLE {_TABLE} DROP COLUMN admin_paused_by")
