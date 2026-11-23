"""`app_user.credential_state` y el tipo de diario `external_account_unlinked` (M25 P6).

Revision ID: 0087_credential_state_and_kind
Revises: 0086_claim_jobs_restore_gate

### Que falta

1. `melora break-glass` solo avisa de que la contrasena que pone debe cambiarse (D-105); no lo obliga. Obligarlo
   necesita un estado por usuario. Tiene un segundo escritor: la reconciliacion de restauracion
   (`backup.reconciliation_reapply`, operacion `MarkCredentialMustChange`), porque una base restaurada trae hashes
   antiguos y el diario registra `credential_changed` pero no el hash (D-88), asi que lo unico seguro es marcar a esos
   usuarios.
2. La 0056 excluyo `external_account_unlinked` a proposito: lo anade M25 con su lector, ampliando el CHECK.

### Columna

`credential_state text NOT NULL DEFAULT 'ok'` con `CHECK (credential_state IN ('ok', 'must_change'))`.
Las filas existentes quedan en `'ok'`: la migracion no fuerza a nadie. Sin `GRANT`: `melora_app` tiene permisos a
nivel de tabla y la columna nueva queda cubierta.

### Idempotencia

`upgrade` puede ejecutarse dos veces (la autorreparacion de la restauracion reaplica la cabeza): `ADD COLUMN IF NOT
EXISTS` y `DROP CONSTRAINT IF EXISTS` antes de `ADD CONSTRAINT`.

### Downgrade

Quita la columna y su CHECK y devuelve el CHECK del `kind` a los nueve valores de la 0056. Si el diario ya contiene
filas `external_account_unlinked`, aborta: el diario es una cadena de hashes y borrar filas lo romperia.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0087_credential_state_and_kind"
down_revision: Union[str, None] = "0086_claim_jobs_restore_gate"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CREDENTIAL_STATES = ("ok", "must_change")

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
    "external_account_unlinked",
)

_NEW_KIND = "external_account_unlinked"
_PREVIOUS_KINDS = tuple(kind for kind in _JOURNAL_KINDS if kind != _NEW_KIND)


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _replace_kind_check(kinds: tuple[str, ...]) -> None:
    op.execute("ALTER TABLE security_journal_entry DROP CONSTRAINT IF EXISTS ck_security_journal_entry_kind")
    op.execute(
        "ALTER TABLE security_journal_entry ADD CONSTRAINT ck_security_journal_entry_kind "
        f"CHECK (kind IN ({_in_list(kinds)}))"
    )


def upgrade() -> None:
    op.execute("ALTER TABLE app_user ADD COLUMN IF NOT EXISTS credential_state text NOT NULL DEFAULT 'ok'")
    op.execute("ALTER TABLE app_user DROP CONSTRAINT IF EXISTS ck_app_user_credential_state")
    op.execute(
        "ALTER TABLE app_user ADD CONSTRAINT ck_app_user_credential_state "
        f"CHECK (credential_state IN ({_in_list(_CREDENTIAL_STATES)}))"
    )
    _replace_kind_check(_JOURNAL_KINDS)


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM security_journal_entry WHERE kind = '{_NEW_KIND}') THEN
                RAISE EXCEPTION '0087 downgrade: el diario contiene filas {_NEW_KIND}; borrarlas romperia la cadena';
            END IF;
        END
        $$
        """
    )
    _replace_kind_check(_PREVIOUS_KINDS)
    op.execute("ALTER TABLE app_user DROP CONSTRAINT IF EXISTS ck_app_user_credential_state")
    op.execute("ALTER TABLE app_user DROP COLUMN IF EXISTS credential_state")
