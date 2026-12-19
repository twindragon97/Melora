"""Época de purga del estado de generación de mixes.

Revision ID: 0093_purge_epoch
Revises: 0092_graph_claim_lease

### Que hace

`mix_generation_state.purge_epoch bigint NOT NULL DEFAULT 0` con CHECK `>= 0`. Las purgas de lo generado dejan
de borrar la fila del estado y suben la epoca (y reponen `demand`, `not_before` y `cycle_turns`): un turno de
generacion en vuelo lleva la epoca con la que se reclamo y, si ya no coincide, descarta su resultado.

### Permisos

- `melora_app` gana `SELECT (purge_epoch)` y `UPDATE (purge_epoch, demand, not_before, cycle_turns)`. Ya tenia
  `SELECT (user_id)`, `SELECT (demand)`, `DELETE` y `UPDATE (demand, not_before)`; falta `purge_epoch` y la
  escritura de `cycle_turns`.
- `melora_worker` tiene la tabla entera desde 0047 y la columna nueva le llega sola.

### Idempotencia y downgrade

La autorreparacion de la restauracion puede reaplicar la cabeza: `ADD COLUMN IF NOT EXISTS` (el CHECK va en la
misma sentencia, asi que se salta con ella) y los GRANT son idempotentes. El `downgrade` quita la columna (y con
ella su CHECK y su permiso) y revoca el `UPDATE (cycle_turns)` que esta migracion concedio.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0093_purge_epoch"
down_revision: Union[str, None] = "0092_graph_claim_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(
        "ALTER TABLE mix_generation_state ADD COLUMN IF NOT EXISTS purge_epoch bigint NOT NULL DEFAULT 0 "
        "CONSTRAINT ck_mix_generation_state_purge_epoch CHECK (purge_epoch >= 0)"
    )
    op.execute(f'GRANT SELECT (purge_epoch) ON mix_generation_state TO "{app_role}"')
    op.execute(
        f"GRANT UPDATE (purge_epoch, demand, not_before, cycle_turns) ON mix_generation_state "
        f'TO "{app_role}"'
    )


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE UPDATE (cycle_turns) ON mix_generation_state FROM "{app_role}"')
    op.execute("ALTER TABLE mix_generation_state DROP COLUMN IF EXISTS purge_epoch")
