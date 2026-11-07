"""`user_avatar`: la foto de perfil de cada usuario (M24a-1b S3, m24a-users §2.2, ADR-0039 §9).

Revision ID: 0059_user_avatar
Revises: 0058_app_user_email_optional
Create Date: 2026-11-07

La fila apunta a un fichero en disco por `file_key`, que es aleatorio y nunca viene del cliente. El CHECK fija
su alfabeto y su longitud (32 hexadecimales en minuscula) para que ningun valor con `/`, `..` o mayusculas
pueda llegar a componer una ruta; es la misma expresion que `melora.media.avatar_key.AVATAR_FILE_KEY_PATTERN`
(una prueba de arquitectura las compara).

`ON DELETE CASCADE`, como el resto de tablas de usuario: borrar la cuenta borra la fila. El fichero huerfano lo
barre S4.

Permisos: `S/I/U/D` a `melora_app`; nada al worker (el worker no sirve ni toca avatares).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0059_user_avatar"
down_revision: Union[str, None] = "0058_app_user_email_optional"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.create_table(
        "user_avatar",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("file_key", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.UniqueConstraint("file_key", name="uq_user_avatar_file_key"),
        sa.CheckConstraint("file_key ~ '^[0-9a-f]{32}$'", name="ck_user_avatar_file_key"),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png')", name="ck_user_avatar_content_type"
        ),
        sa.CheckConstraint(
            "width > 0 AND height > 0 AND bytes > 0", name="ck_user_avatar_positive_sizes"
        ),
    )
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON user_avatar TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("user_avatar")
