"""`credential_reset`: reset de credencial emitido por un admin (M24a-4 S1a, ADR-0039 §3).

Revision ID: 0063_credential_reset
Revises: 0062_invitation
Create Date: 2026-11-08

Solo se guarda el SHA-256 del codigo normalizado (`token_hash`, 32 bytes); el codigo en claro nunca llega a la base.
`user_id` es el objetivo del reset y `created_by_user_id` quien lo emitio; las dos FK hacia `app_user` son
`ON DELETE CASCADE`.

Un token "vivo" es el no revocado y no consumido (`revoked_at IS NULL AND used_at IS NULL`). El indice unico
parcial `uq_credential_reset_one_live_per_user` deja como mucho uno por usuario objetivo y refuerza "emitir uno
nuevo revoca el anterior". La caducidad no puede ir en el predicado: `now()` no es inmutable y Postgres no admite
funciones volatiles en un indice parcial; un token caducado sigue "vivo" para el indice hasta que se revoca o se
purga, y el emisor lo revoca en la misma transaccion en que emite el siguiente.

Permisos: `S/I/U/D` a `melora_app`; solo `S/D` al worker, que purga las terminales a los 30 dias.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0063_credential_reset"
down_revision: Union[str, None] = "0062_invitation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.create_table(
        "credential_reset",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", postgresql.BYTEA(), nullable=False),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("link_base_url", sa.Text(), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_credential_reset_token_hash"),
        sa.CheckConstraint("length(token_hash) = 32", name="ck_credential_reset_token_hash_length"),
        sa.CheckConstraint("expires_at > created_at", name="ck_credential_reset_expires_after_created"),
        sa.CheckConstraint("failed_attempts >= 0", name="ck_credential_reset_failed_attempts_nonnegative"),
        sa.CheckConstraint("length(link_base_url) <= 2048", name="ck_credential_reset_link_base_length"),
    )
    op.create_index("ix_credential_reset_user_id", "credential_reset", ["user_id"])
    op.create_index("ix_credential_reset_created_by_user_id", "credential_reset", ["created_by_user_id"])
    op.create_index("ix_credential_reset_expires_at", "credential_reset", ["expires_at"])
    op.create_index(
        "uq_credential_reset_one_live_per_user",
        "credential_reset",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL AND used_at IS NULL"),
    )
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON credential_reset TO "{app_role}"')
    op.execute(f'GRANT SELECT, DELETE ON credential_reset TO "{worker_role}"')


def downgrade() -> None:
    op.drop_index("uq_credential_reset_one_live_per_user", table_name="credential_reset")
    op.drop_index("ix_credential_reset_expires_at", table_name="credential_reset")
    op.drop_index("ix_credential_reset_created_by_user_id", table_name="credential_reset")
    op.drop_index("ix_credential_reset_user_id", table_name="credential_reset")
    op.drop_table("credential_reset")
