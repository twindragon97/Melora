"""Espejo en base de datos del diario de seguridad (M24a-1a, ADR-0039 §6).

Revision ID: 0056_security_journal
Revises: 0055_user_subject_digest
Create Date: 2026-11-06

El diario de seguridad es un fichero `journal.jsonl` con encadenado (ver `platform/security_journal/format.py`).
Estas dos tablas son su espejo transaccional: `stage` inserta la fila dentro de la transaccion del llamante y
`flush` vuelca al fichero despues del commit, marcando `journaled_at`.

### `instance_id`

No existia ningun identificador de instancia en el codigo ni en el llavero (grep de `instance_id` en `src`: nada),
asi que la fila de estado lo crea con `gen_random_uuid()`. El arranque de `api` (S5) lo compara con el del fichero.

### `subject_digest`: `bytea` de 32 bytes

Mismo tipo que `app_user.subject_digest` (0055) y `user_tombstone.subject_digest` (0007), no `text` hex como
proponia la spec: asi se copia tal cual. En la linea del fichero se serializa en hex.

### Tipos del diario

`_JOURNAL_KINDS` es una tupla literal porque las pruebas de arquitectura la leen con `ast`. `external_account_unlinked`
no entra: lo anade M25 con su lector, en una migracion propia que ampliara el CHECK.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0056_security_journal"
down_revision: Union[str, None] = "0055_user_subject_digest"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JOURNAL_KINDS = (
    "journal_initialized",
    "user_deleted",
    "user_disabled",
    "user_enabled",
    "role_changed",
    "permissions_changed",
    "owner_transferred",
    "credential_changed",
    "tombstones_overridden",
)

_KINDS_SQL = ", ".join(f"'{kind}'" for kind in _JOURNAL_KINDS)


def upgrade() -> None:
    op.create_table(
        "security_journal_state",
        sa.Column("id", sa.Boolean(), primary_key=True, server_default=sa.text("true")),
        sa.Column("instance_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("journal_generation", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("id", name="ck_security_journal_state_single_row"),
        sa.CheckConstraint("journal_generation >= 0", name="ck_security_journal_state_generation"),
    )
    op.execute(
        "INSERT INTO security_journal_state (id, instance_id, journal_generation) "
        "VALUES (true, gen_random_uuid(), 0)"
    )

    op.create_table(
        "security_journal_entry",
        sa.Column("generation", sa.BigInteger(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("subject_digest", sa.LargeBinary(), nullable=True),
        sa.Column("digest_key_version", sa.Integer(), nullable=True),
        sa.Column(
            "tombstone_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user_tombstone.id"),
            nullable=True,
        ),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("journaled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"kind IN ({_KINDS_SQL})", name="ck_security_journal_entry_kind"),
        sa.CheckConstraint("generation >= 1", name="ck_security_journal_entry_generation"),
        sa.CheckConstraint(
            "octet_length(subject_digest) = 32", name="ck_security_journal_entry_digest_length"
        ),
        sa.CheckConstraint(
            "digest_key_version >= 1", name="ck_security_journal_entry_digest_key_version"
        ),
        sa.CheckConstraint(
            "(subject_digest IS NULL) = (digest_key_version IS NULL)",
            name="ck_security_journal_entry_digest_pair",
        ),
        # Solo el arranque del diario no habla de nadie.
        sa.CheckConstraint(
            "(subject_digest IS NULL) = (kind = 'journal_initialized')",
            name="ck_security_journal_entry_subject",
        ),
    )
    op.create_index(
        "ix_security_journal_entry_pending",
        "security_journal_entry",
        ["generation"],
        postgresql_where=sa.text("journaled_at IS NULL"),
    )

    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, INSERT ON security_journal_entry, security_journal_state TO "{app_role}"')
    op.execute(f'GRANT UPDATE (journaled_at) ON security_journal_entry TO "{app_role}"')
    op.execute(f'GRANT UPDATE (journal_generation) ON security_journal_state TO "{app_role}"')
    # Sin ninguna concesion para el worker.


def downgrade() -> None:
    op.drop_index("ix_security_journal_entry_pending", table_name="security_journal_entry")
    op.drop_table("security_journal_entry")
    op.drop_table("security_journal_state")
