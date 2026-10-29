"""Permiso de columna para que el runner de importaciones resuelva expedientes (M20 S5a).

Revision ID: 0043_match_resolution_grants
Revises: 0042_spotify_import
Create Date: 2026-10-29

`0012` dejó `melora_app` con `UPDATE` sólo sobre `state`, `resolved_by_stage` y `updated_at`
(y `0015` sobre `chosen_video_id`): un expediente era inmutable salvo su desenlace. Resolver
un expediente de importación sin pista (spec M20 §2.4) escribe además dos columnas que
hasta ahora sólo se fijaban al insertar:

- `track_id`: la pista a la que el expediente quedó asociado (ADR-0032 §2). Es lo que hace
  que el mapeo sea reutilizable por otros usuarios.
- `failure_kind`: se pone a NULL al salir de `transient_failure`, porque
  `ck_match_resolution_failure_only_when_transient` lo exige.

No se concede nada más: ni `UPDATE` de tabla entera ni `DELETE` (el expediente sigue siendo
evidencia, `0012`). Sin cambios para `melora_worker`.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0043_match_resolution_grants"
down_revision: Union[str, None] = "0042_spotify_import"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("track_id", "failure_kind")


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for column in _COLUMNS:
        op.execute(f'GRANT UPDATE ({column}) ON match_resolution TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for column in _COLUMNS:
        op.execute(f'REVOKE UPDATE ({column}) ON match_resolution FROM "{app_role}"')
