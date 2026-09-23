"""Extensiones iniciales: pg_trgm y unaccent.

Revision ID: 0001_initial_extensions
Revises:
Create Date: 2026-09-23

Nada más entra en esta migración: cada tabla llega con su propio milestone
(instrucción explícita de la tarea de M1). `IF NOT EXISTS` la hace
idempotente: volver a ejecutar `upgrade head` no cambia nada.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0001_initial_extensions"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
