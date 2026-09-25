"""Las primeras tablas reales del producto: `app_user` y `session`.

Revision ID: 0002_identity
Revises: 0001_initial_extensions
Create Date: 2026-09-25

Módulo 1, Identity & Access (ADR-0003 §64). Deriva de
`docs/specifications/m3-login.md` §5: columnas, índices y `GRANT` son los que
fija esa sección, no una interpretación libre del ADR.

`role`/`status` son columnas, no un sistema de permisos: existen porque
`ux_app_user_single_active_owner` las necesita y porque el bootstrap del
Owner tiene que escribir `role = 'owner'`. Los paquetes de rol y la
evaluación de permisos son M5.

La migración concede sus propios permisos al final de `upgrade()` (patrón de
`data/migrate.py:grant_alembic_version_read`): el nombre del rol de
`melora_app` sale de la configuración del proceso y se valida con
`validate_role_name` antes de interpolarlo, porque este `GRANT` se ejecuta
como `melora_owner`, el propietario del esquema.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0002_identity"
down_revision: Union[str, None] = "0001_initial_extensions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # `id` es `uuid` sin `server_default`: ADR-0011 §1 exige identificadores
    # opacos generados por la aplicación (UUID v4), y `gen_random_uuid()`
    # obligaría a habilitar `pgcrypto`, que no está entre las extensiones
    # aceptadas (§5.1 de la especificación de M3).
    op.create_table(
        "app_user",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('owner', 'admin', 'listener')", name="ck_app_user_role"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="ck_app_user_status"),
    )
    # Índices funcionales sobre `lower(...)`, no `citext`: evita una extensión
    # más y hace que la unicidad y la comparación del login usen exactamente
    # la misma normalización.
    op.execute("CREATE UNIQUE INDEX ux_app_user_username ON app_user (lower(username))")
    op.execute("CREATE UNIQUE INDEX ux_app_user_email ON app_user (lower(email))")
    # Invariante "exactamente un Owner activo" (ADR-0006 §2) como restricción
    # de base de datos: un índice único parcial sobre una expresión constante
    # por fila, no una comprobación de código.
    op.execute(
        "CREATE UNIQUE INDEX ux_app_user_single_active_owner "
        "ON app_user (role) WHERE role = 'owner' AND status = 'active'"
    )

    op.create_table(
        "session",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access_token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("device_name", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("remember_device", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        # Sin escritor hasta M4, pero enumeradas literalmente en ADR-0006 §5:
        # una tabla que contradice su ADR el día que nace es peor que tres
        # columnas nulas (§5.2 de la especificación de M3).
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("reauth_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_session_user_id", "session", ["user_id"])

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON app_user, session TO "{app_role}"')
    # Deliberadamente sin TRUNCATE/TRIGGER/ALTER para melora_app (ADR-0004
    # §7.1) y sin ninguna concesión para melora_worker (no hay trabajo de
    # fondo de identidad en M3).


def downgrade() -> None:
    op.drop_table("session")
    op.execute("DROP INDEX ux_app_user_single_active_owner")
    op.execute("DROP INDEX ux_app_user_email")
    op.execute("DROP INDEX ux_app_user_username")
    op.drop_table("app_user")
