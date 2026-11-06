"""`app_user.subject_digest` y `digest_key_version`, inmutables una vez escritos (M24a-1a, ADR-0039 H1 y N3).

Revision ID: 0055_user_subject_digest
Revises: 0054_radio_refill
Create Date: 2026-11-06

El digest de un usuario (`HMAC-SHA256(k_tombstone, user_id)`) es hoy una cuenta que `user_deletion.py` hace al
borrar. Pasa a vivir en `app_user` desde que se crea la cuenta, para que el diario de seguridad y el borrado lean
el mismo valor (H1: no hay dos fuentes del digest).

### Tipo: `bytea` de 32 bytes, no `text` hex

La spec (m24a-users.md §1.2) proponía `text` hex, pero `user_tombstone.subject_digest` (0007) es `bytea` con
`CHECK (octet_length = 32)` y `compute_subject_digest` devuelve `bytes`. Se usa **el mismo tipo y la misma
representación** para que el disparador compare con el tombstone sin conversión y M24a-5 lea la columna tal cual.

### Qué impone el disparador (N3)

Un digest escrito no se puede reescribir: si se pudiera, un `UPDATE` cambiaría la identidad pseudónima de una
cuenta viva (o la dejaría sin ella), y el borrado y el diario dejarían de hablar de la misma persona.

- `INSERT`: los dos campos no nulos y el digest sin tombstone.
- `UPDATE`: sólo `NULL -> valor` en **ambas** columnas a la vez (el relleno de cuentas anteriores), con el digest
  sin tombstone. Cualquier cambio de un valor ya escrito, incluida sólo la versión, o ponerlo a `NULL`, falla.
  Reescribir exactamente el mismo par no cambia nada y se admite: así dos rellenos concurrentes (el segundo ve
  la fila ya rellena al desbloquearse) dejan el mismo valor en vez de fallar.

### Función `SECURITY DEFINER`

Lee `public.user_tombstone`, que `melora_app` no necesita leer para insertar usuarios. `search_path` fijo a
`pg_catalog, pg_temp` (sin `public`, que `melora_app` puede sombrear con tablas temporales, auditoría A1) y todo
calificado `public.`, como `audit_ensure_started` en 0008. `EXECUTE` fuera de `PUBLIC`: una función de disparador
no necesita `EXECUTE` en quien dispara.

### Códigos de error estables

Constantes de módulo; la prueba de integración (I1) las importa y las compara. `SQLSTATE` propios de la clase
`ME` (migración de esquema de M24a), sin colisión con los `MLR..` del planificador.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0055_user_subject_digest"
down_revision: Union[str, None] = "0054_radio_refill"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_DIGEST_REQUIRED = "ME001"
SQLSTATE_DIGEST_IMMUTABLE = "ME002"
SQLSTATE_DIGEST_PARTIAL = "ME003"
SQLSTATE_DIGEST_TOMBSTONED = "ME004"

MESSAGE_DIGEST_REQUIRED = "app_user exige subject_digest y digest_key_version al insertar (M24a N3)"
MESSAGE_DIGEST_IMMUTABLE = (
    "app_user.subject_digest y digest_key_version son inmutables: solo admiten NULL -> valor (M24a N3)"
)
MESSAGE_DIGEST_PARTIAL = "app_user.subject_digest y digest_key_version se escriben juntos o ninguno (M24a N3)"
MESSAGE_DIGEST_TOMBSTONED = "app_user: ese subject_digest ya tiene un tombstone (M24a N3)"

_FUNCTION_NAME = "app_user_subject_digest_guard"
_TRIGGER_NAME = "trg_app_user_subject_digest_guard"
_INDEX_NAME = "uq_app_user_subject_digest"

_GUARD_FUNCTION = f"""
CREATE FUNCTION public.{_FUNCTION_NAME}() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    -- Una sola columna escrita es siempre un error, en INSERT y en UPDATE.
    IF (NEW.subject_digest IS NULL) <> (NEW.digest_key_version IS NULL) THEN
        RAISE EXCEPTION '{MESSAGE_DIGEST_PARTIAL}'
            USING ERRCODE = '{SQLSTATE_DIGEST_PARTIAL}';
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.subject_digest IS NULL THEN
            RAISE EXCEPTION '{MESSAGE_DIGEST_REQUIRED}'
                USING ERRCODE = '{SQLSTATE_DIGEST_REQUIRED}';
        END IF;
    ELSE
        IF OLD.subject_digest IS NOT NULL THEN
            -- Reescribir el mismo par no cambia nada (relleno concurrente); cualquier otra cosa si.
            IF NEW.subject_digest IS NOT DISTINCT FROM OLD.subject_digest
               AND NEW.digest_key_version IS NOT DISTINCT FROM OLD.digest_key_version THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '{MESSAGE_DIGEST_IMMUTABLE}'
                USING ERRCODE = '{SQLSTATE_DIGEST_IMMUTABLE}';
        END IF;
        -- NULL -> NULL: nada que comprobar.
        IF NEW.subject_digest IS NULL THEN
            RETURN NEW;
        END IF;
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.user_tombstone WHERE subject_digest = NEW.subject_digest
    ) THEN
        RAISE EXCEPTION '{MESSAGE_DIGEST_TOMBSTONED}'
            USING ERRCODE = '{SQLSTATE_DIGEST_TOMBSTONED}';
    END IF;
    RETURN NEW;
END;
$body$
"""

_REVOKE_EXECUTE = f"REVOKE ALL ON FUNCTION public.{_FUNCTION_NAME}() FROM PUBLIC"

_CREATE_TRIGGER = (
    f"CREATE TRIGGER {_TRIGGER_NAME} "
    "BEFORE INSERT OR UPDATE OF subject_digest, digest_key_version ON public.app_user "
    f"FOR EACH ROW EXECUTE FUNCTION public.{_FUNCTION_NAME}()"
)


def upgrade() -> None:
    op.add_column("app_user", sa.Column("subject_digest", sa.LargeBinary(), nullable=True))
    op.add_column("app_user", sa.Column("digest_key_version", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_app_user_digest_pair",
        "app_user",
        "(subject_digest IS NULL) = (digest_key_version IS NULL)",
    )
    # Misma forma que `user_tombstone` (0007): HMAC-SHA256, 32 bytes exactos.
    op.create_check_constraint(
        "ck_app_user_subject_digest_length", "app_user", "octet_length(subject_digest) = 32"
    )
    op.create_check_constraint(
        "ck_app_user_digest_key_version", "app_user", "digest_key_version >= 1"
    )
    # Los NULL del periodo de relleno no chocan entre si.
    op.create_index(_INDEX_NAME, "app_user", ["subject_digest"], unique=True)

    op.execute(_GUARD_FUNCTION)
    op.execute(_REVOKE_EXECUTE)
    op.execute(_CREATE_TRIGGER)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER {_TRIGGER_NAME} ON public.app_user")
    op.execute(f"DROP FUNCTION public.{_FUNCTION_NAME}()")
    op.drop_index(_INDEX_NAME, table_name="app_user")
    op.drop_constraint("ck_app_user_digest_key_version", "app_user", type_="check")
    op.drop_constraint("ck_app_user_subject_digest_length", "app_user", type_="check")
    op.drop_constraint("ck_app_user_digest_pair", "app_user", type_="check")
    op.drop_column("app_user", "digest_key_version")
    op.drop_column("app_user", "subject_digest")
