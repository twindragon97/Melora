"""M24b S2a: `melora_app` puede leer `lastfm_cache_usage.measured_at` (cifras de la instancia).

Revision ID: 0069_instance_read_grants
Revises: 0068_job_admin_priority_grant

`docs/specifications/m24b-instance.md` 2.6.

- La 0048 concedio a `melora_app` `SELECT (category, bytes)` sobre `lastfm_cache_usage`; `measured_at` quedo fuera
  y la pantalla «Storage» la necesita. Es lo unico que faltaba: se comprobo con `has_column_privilege` contra
  `melora_ci` que `melora_app` ya lee las columnas de `acquisition_job`, `acquisition_scheduler`, `playlist_import`,
  `lastfm_link` y `lastfm_instance_state` que S2b y S3 consultan (SELECT de tabla de la 0016/0035/0042/0044/0045).
- El `GRANT` es por columna y solo de `measured_at`. El `downgrade` revoca solo esa columna, para no quitar lo
  que concedio la 0048.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0069_instance_read_grants"
down_revision: Union[str, None] = "0068_job_admin_priority_grant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("GRANT SELECT (measured_at) ON public.lastfm_cache_usage TO melora_app")


def downgrade() -> None:
    op.execute("REVOKE SELECT (measured_at) ON public.lastfm_cache_usage FROM melora_app")
