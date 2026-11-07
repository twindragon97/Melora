"""`invitation`: invitaciones con codigo canjeable (M24a-3 S1b, ADR-0039 §2).

Revision ID: 0062_invitation
Revises: 0061_grant_column_privileges
Create Date: 2026-11-07

Solo se guarda el SHA-256 del codigo normalizado (`code_hash`, 32 bytes); el codigo en claro nunca llega a la base.
`offered_role` nunca puede ser `owner`: el CHECK lo impide aunque el codigo de la API fallase.

Las dos FK hacia `app_user` son `ON DELETE CASCADE`. La tabla **no** entra en `USER_SCOPED_TABLES`: ese registro
es de una columna por tabla y se construye sobre `user_id`, que aqui no existe (excepcion documentada en
ADR-0039 §2).

Permisos: `S/I/U/D` a `melora_app`; solo `S/D` al worker, que purga las terminales a los 30 dias.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0062_invitation"
down_revision: Union[str, None] = "0061_grant_column_privileges"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.create_table(
        "invitation",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code_hash", postgresql.BYTEA(), nullable=False),
        sa.Column("offered_role", sa.Text(), nullable=False),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("uses", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("link_base_url", sa.Text(), nullable=False),
        sa.Column(
            "redeemed_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("code_hash", name="uq_invitation_code_hash"),
        sa.CheckConstraint("length(code_hash) = 32", name="ck_invitation_code_hash_length"),
        sa.CheckConstraint("offered_role IN ('listener', 'admin')", name="ck_invitation_offered_role"),
        sa.CheckConstraint("expires_at > created_at", name="ck_invitation_expires_after_created"),
        sa.CheckConstraint("max_uses >= 1", name="ck_invitation_max_uses_positive"),
        sa.CheckConstraint("uses >= 0 AND uses <= max_uses", name="ck_invitation_uses_within_max"),
        sa.CheckConstraint("failed_attempts >= 0", name="ck_invitation_failed_attempts_nonnegative"),
        sa.CheckConstraint("length(link_base_url) <= 2048", name="ck_invitation_link_base_length"),
    )
    op.create_index("ix_invitation_created_by_user_id", "invitation", ["created_by_user_id"])
    op.create_index("ix_invitation_expires_at", "invitation", ["expires_at"])
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON invitation TO "{app_role}"')
    op.execute(f'GRANT SELECT, DELETE ON invitation TO "{worker_role}"')


def downgrade() -> None:
    op.drop_index("ix_invitation_expires_at", table_name="invitation")
    op.drop_index("ix_invitation_created_by_user_id", table_name="invitation")
    op.drop_table("invitation")
