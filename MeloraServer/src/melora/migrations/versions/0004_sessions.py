"""Esquema de sesiones reales: caducidad de la sesión entera y `refresh_token`.

Revision ID: 0004_sessions
Revises: 0003_single_owner
Create Date: 2026-09-25

`docs/specifications/m4-sessions.md` §2 ("M4 — Sesión, refresh, 'Remember
this device' y logout"). Esta migración es el paso 2 del §9 de esa
especificación: el esquema. El paso 3 (`require_session`, la validación) vive
en `identity/session_validation.py` e `interfaces/http/authentication.py`, y
consume las columnas y la tabla que se crean aquí; los pasos 4 y 5 (rotación
de refresh y los endpoints de sesión/logout) son encargos aparte.

### Columnas nuevas de `session` (§2.1)

`expires_at` es cuándo muere **la sesión entera**, no el access token
(`access_token_expires_at`, de M3, sigue siendo la caducidad corta de 900 s).
`absolute_expires_at` es el tope duro fijado al iniciar sesión. Una sesión
está viva si y solo si `revoked_at IS NULL AND now() < expires_at`: una sola
condición, para no repetir el error de tener dos criterios de "viva" en
sitios distintos (§2.1, último párrafo).

Backfill de las filas existentes (las sesiones de M3, sin refresh token y sin
forma de sobrevivir útilmente a M4): `created_at + interval '24 horas'`, el
peor caso, que además dobla como valor por defecto para toda inserción
futura que no fije estas dos columnas explícitamente -- el `INSERT` de
`identity/login.py` (M3) no las menciona, y sigue sin tener que hacerlo hasta
que el milestone que integra "Remember this device" con el login (M4, pasos
4-5 del §9, fuera del alcance de esta tarea) calcule el valor correcto según
`remember_device`. Hasta entonces, toda sesión nueva muere a las 24h exactas
igual que las heredadas de M3, que es exactamente lo que corresponde: sin
refresh, "recordar este dispositivo" no significa nada todavía.

### `refresh_token` (§2.2)

Se crea la tabla completa (con el índice único parcial de "como máximo un
`active` por sesión") aunque su primer escritor real -- la rotación de
`POST /api/v1/auth/refresh` -- llega en un encargo posterior: la
especificación fija el esquema entero en el paso 2 del §9, no solo lo que ya
tiene consumidor.

No lleva `user_id` (ver el comentario de `data/user_scoped_tables.py`): el
borrado de un usuario llega por la cascada `app_user -> session ->
refresh_token`.

### Permisos

Igual que `0002_identity`: la migración concede sus propios permisos al
final de `upgrade()`, con el nombre de rol de `melora_app` validado contra
`_VALID_ROLE_NAME` antes de interpolarlo (ADR-0004 §7.1). Nada para
`melora_worker`: no hay trabajo de fondo sobre sesiones.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0004_sessions"
down_revision: Union[str, None] = "0003_single_owner"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Mismo valor que el backfill de las filas existentes (ver docstring del
# módulo): el peor caso para las sesiones heredadas de M3 y el valor por
# defecto para las que se creen antes de que el login sepa calcular el TTL
# real de "Remember this device".
_DEFAULT_SESSION_TTL_SQL = "now() + interval '24 hours'"


def upgrade() -> None:
    # Nullable primero, para poder rellenar las filas existentes; se cierra
    # con NOT NULL (y el `server_default` para toda inserción futura) una vez
    # que ninguna fila puede quedar con `NULL`.
    op.add_column(
        "session",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "session",
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE session SET "
        "expires_at = created_at + interval '24 hours', "
        "absolute_expires_at = created_at + interval '24 hours' "
        "WHERE expires_at IS NULL"
    )
    op.alter_column(
        "session",
        "expires_at",
        nullable=False,
        server_default=sa.text(_DEFAULT_SESSION_TTL_SQL),
    )
    op.alter_column(
        "session",
        "absolute_expires_at",
        nullable=False,
        server_default=sa.text(_DEFAULT_SESSION_TTL_SQL),
    )

    # §2.1: la consulta de la lista de dispositivos (M4, paso 5) y la que
    # necesitaría cualquier recorrido de "sesiones vivas de este usuario".
    op.execute(
        "CREATE INDEX ix_session_user_alive ON session (user_id, expires_at) "
        "WHERE revoked_at IS NULL"
    )

    op.create_table(
        "refresh_token",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("session.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "replaced_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("refresh_token.id"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'rotated', 'revoked')", name="ck_refresh_token_status"
        ),
    )
    op.create_index("ix_refresh_token_session_id", "refresh_token", ["session_id"])
    # Invariante de esquema (§2.2): como máximo un `active` por sesión, para
    # que dos rotaciones concurrentes no puedan dejar dos tokens vivos ni
    # siquiera si la lógica de aplicación se equivoca. Misma técnica que
    # `ux_app_user_single_owner` (0003): la invariante peligrosa vive en el
    # esquema, no solo en el código que la escribe.
    op.execute(
        "CREATE UNIQUE INDEX ux_refresh_token_one_active ON refresh_token (session_id) "
        "WHERE status = 'active'"
    )

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON refresh_token TO "{app_role}"')
    # Deliberadamente sin TRUNCATE/TRIGGER/ALTER (ADR-0004 §7.1) y sin
    # ninguna concesión para melora_worker.


def downgrade() -> None:
    op.drop_table("refresh_token")
    op.execute("DROP INDEX ix_session_user_alive")
    op.drop_column("session", "absolute_expires_at")
    op.drop_column("session", "expires_at")
