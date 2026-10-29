"""Vincular Last.fm (M21 S3): `lastfm_link` y `lastfm_link_pending`.

Revision ID: 0044_lastfm_link
Revises: 0043_match_resolution_grants
Create Date: 2026-10-29

ADR-0033 punto 4 (modelo de datos) con la enmienda DM-3 de
`docs/specifications/m21-lastfm-link.md` §2.3.

- `lastfm_link`: el vínculo vigente, uno por usuario. «No vinculado» es ausencia de fila.
  `lastfm_username_key` es la forma normalizada para la unicidad global (D-288.6: una
  cuenta de Last.fm por servidor) y el `CHECK` obliga a que sea `lower(lastfm_username)`:
  la aplicación la calcula y la base impide que las dos diverjan. La `sk` y el token se
  guardan cifrados (`platform/field_encryption.py`) junto a su `key_version`, que es lo
  que `read_versions_in_use` lee para no regenerar en silencio un llavero perdido.
- `lastfm_link_pending`: la vinculación en curso, una por usuario. DM-3: un fallo terminal
  no borra la fila; la deja con `outcome` y `finished_at` y con las tres columnas `token_*`
  a NULL, de modo que el motivo sobrevive a la relectura. `CHECK`: `outcome IS NULL` si y
  sólo si el token está completo; y el token es todo o nada.

Permisos. `melora_app` tiene todo en las dos. `melora_worker` (el sondeo, ADR-0033 punto
9) lee y actualiza/borra los pendientes y, al confirmar, inserta el vínculo y sustituye uno
en `auth_error` (DELETE; lee sólo `user_id` y `status`); no actualiza vínculos. Además lee
`id, display_name, role` de `app_user` para la instantánea de actor de la auditoría.

Downgrade: descarta las dos tablas enteras, y con ellas los vínculos, que no se recuperan:
las `sk` guardadas desaparecen y cada usuario tendrá que volver a vincular.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0044_lastfm_link"
down_revision: Union[str, None] = "0043_match_resolution_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LASTFM_LINK_STATUSES = ("linked", "auth_error")
_LASTFM_PENDING_OUTCOMES = (
    "expired",
    "already_linked_elsewhere",
    "rejected",
    "provider_error",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    op.create_table(
        "lastfm_link",
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("lastfm_username", sa.Text(), nullable=False),
        sa.Column("lastfm_username_key", sa.Text(), nullable=False),
        sa.Column("session_key_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("session_key_key_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column(
            "status_changed_at", sa.DateTime(timezone=True), nullable=False, server_default=now
        ),
        sa.UniqueConstraint("lastfm_username_key", name="uq_lastfm_link_username_key"),
        sa.CheckConstraint(
            "char_length(lastfm_username) > 0", name="ck_lastfm_link_username_not_empty"
        ),
        sa.CheckConstraint(
            "lastfm_username_key = lower(lastfm_username)",
            name="ck_lastfm_link_username_key_normalized",
        ),
        sa.CheckConstraint(
            "session_key_key_version >= 1", name="ck_lastfm_link_session_key_version"
        ),
        sa.CheckConstraint(_in_list("status", _LASTFM_LINK_STATUSES), name="ck_lastfm_link_status"),
    )

    op.create_table(
        "lastfm_link_pending",
        sa.Column(
            "user_id",
            uuid_type,
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("token_hash", sa.LargeBinary(), nullable=True),
        sa.Column("token_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("token_key_version", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_poll_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_lastfm_link_pending_token_hash"),
        sa.CheckConstraint(
            "outcome IS NULL OR " + _in_list("outcome", _LASTFM_PENDING_OUTCOMES),
            name="ck_lastfm_link_pending_outcome",
        ),
        sa.CheckConstraint(
            "token_key_version IS NULL OR token_key_version >= 1",
            name="ck_lastfm_link_pending_token_version",
        ),
        # DM-3: vivo (sin `outcome`) si y sólo si lleva el token completo...
        sa.CheckConstraint(
            "(outcome IS NULL) = (token_hash IS NOT NULL AND token_ciphertext IS NOT NULL "
            "AND token_key_version IS NOT NULL)",
            name="ck_lastfm_link_pending_outcome_matches_token",
        ),
        # ...y el token es todo o nada: un terminal no conserva restos de él.
        sa.CheckConstraint(
            "(token_hash IS NULL) = (token_ciphertext IS NULL) "
            "AND (token_hash IS NULL) = (token_key_version IS NULL)",
            name="ck_lastfm_link_pending_token_all_or_none",
        ),
        sa.CheckConstraint(
            "(outcome IS NULL) = (finished_at IS NULL)",
            name="ck_lastfm_link_pending_finished_matches_outcome",
        ),
    )
    op.create_index(
        "ix_lastfm_link_pending_next_poll",
        "lastfm_link_pending",
        ["next_poll_at"],
        postgresql_where=sa.text("outcome IS NULL"),
    )
    # Purga de terminales a las 24 h (ADR-0033, S7).
    op.create_index(
        "ix_lastfm_link_pending_finished",
        "lastfm_link_pending",
        ["finished_at"],
        postgresql_where=sa.text("finished_at IS NOT NULL"),
    )

    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON lastfm_link TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON lastfm_link_pending TO "{app_role}"')
    # Sondeo (S7): al confirmar inserta el vínculo y, si el usuario tenía uno en `auth_error`, lo
    # sustituye (DM-9: `DELETE ... WHERE status = 'auth_error'` antes del INSERT), así que necesita
    # DELETE. Lo único que lee de `lastfm_link` son `user_id` y `status` (el filtro de ese DELETE);
    # nunca la `sk` cifrada. Sin UPDATE: el worker no cambia vínculos.
    op.execute(f'GRANT SELECT (user_id, status), INSERT, DELETE ON lastfm_link TO "{worker_role}"')
    op.execute(f'GRANT SELECT, UPDATE, DELETE ON lastfm_link_pending TO "{worker_role}"')
    # La entrada de auditoría del sondeo lleva la instantánea del actor (nombre y rol, ADR-0006
    # §13.1), que sale de `app_user`. Sólo esas tres columnas: ni hash de contraseña ni correo.
    op.execute(f'GRANT SELECT (id, display_name, role) ON app_user TO "{worker_role}"')


def downgrade() -> None:
    # Las concesiones de las tablas caen con ellas; la de columnas de `app_user` no.
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'REVOKE SELECT (id, display_name, role) ON app_user FROM "{worker_role}"')
    op.drop_table("lastfm_link_pending")
    op.drop_table("lastfm_link")
