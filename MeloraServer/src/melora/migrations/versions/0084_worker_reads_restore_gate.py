"""`melora_worker` lee las dos tablas de la compuerta de restauracion (M25 P4, ronda dos).

Revision ID: 0084_worker_gate_grants
Revises: 0083_reconciling_no_insert

### Por que

ADR-0010 3.3.2 exige que el worker evalue la compuerta en solo lectura antes de trabajar. Hasta hoy
`melora_worker` no podia leer ninguna de las tablas de la compuerta, asi que no podia evaluarla.

### Por que solo DOS tablas y no cuatro

El worker evalua S1, S2 y S3 y nada mas:

- S1 (marcador) es un fichero del montaje de solo lectura de `/data/instance`: no pide nada a la base.
- S2 (base por detras del diario) pide el contador del espejo: `SELECT` sobre `security_journal_state`.
- S3 (reconciliacion sin terminar) pide `restore_reconciliation`.

S4 y S5 no son del worker. S5 compara las versiones de clave de `user_tombstone` con las del llavero, y el worker
**no tiene `k_tombstone`** (ADR-0010 2.3), asi que no necesita `user_tombstone`; y tampoco
`security_journal_entry`, que solo sirve para el `has_journaled` de S4. Ya impiden que `api` abra la compuerta
(3.3.3). Dar mas lectura de la necesaria rompe el minimo privilegio por nada.

Solo `SELECT`: el worker nunca reconcilia. El rol es el **configurado** (`db_worker.user`), no un literal: asi la
concesion y su pareja de revocacion (y la 0082, que revoca al configurado) hablan siempre del mismo rol. `GRANT` ya
concedido no falla en PostgreSQL, asi que la migracion es reaplicable (la autorreparacion reaplica la cabeza).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0084_worker_gate_grants"
down_revision: Union[str, None] = "0083_reconciling_no_insert"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'GRANT SELECT ON TABLE public.restore_reconciliation TO "{worker_role}"')
    op.execute(f'GRANT SELECT ON TABLE public.security_journal_state TO "{worker_role}"')


def downgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'REVOKE SELECT ON TABLE public.security_journal_state FROM "{worker_role}"')
    op.execute(f'REVOKE SELECT ON TABLE public.restore_reconciliation FROM "{worker_role}"')
