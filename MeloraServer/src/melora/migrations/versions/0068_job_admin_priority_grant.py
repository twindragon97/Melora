"""M24c-7 S8a: `melora_app` puede escribir `acquisition_job.admin_priority` («Download next»).

Revision ID: 0068_job_admin_priority_grant
Revises: 0067_queue_admin_writes

`docs/specifications/m24c-downloads.md` 7.2.

- La 0035 (D3-A2) dejo `admin_priority` fuera del `GRANT` de `melora_app` mientras no tuviera escritor. Ahora lo
  tiene: «Download next» lo escribe desde la API, y la funcion de reclamacion del worker lo lee a traves de su
  reserva.
- El `GRANT` es por columna y solo de `admin_priority`; el `INSERT` sigue sin concederse.
- No choca con `_verify_privileges` de la 0035: esa comprobacion solo corre dentro del `upgrade` de la 0035.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0068_job_admin_priority_grant"
down_revision: Union[str, None] = "0067_queue_admin_writes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("GRANT UPDATE (admin_priority) ON public.acquisition_job TO melora_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (admin_priority) ON public.acquisition_job FROM melora_app")
