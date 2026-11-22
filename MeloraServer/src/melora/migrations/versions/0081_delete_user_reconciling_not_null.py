"""`delete_user_account(uuid, text, boolean)` rechaza `p_reconciling` NULL (M25 P4, ronda dos, F2).

Revision ID: 0081_delete_user_not_null
Revises: 0080_restore_audit_purge

### El defecto

La 0079 no declara la funcion `STRICT`, asi que un `p_reconciling` NULL entra y ejecuta. Con NULL cae a la vez:

- el paso 0 (`IF p_reconciling THEN`): la condicion no es verdadera, no se comprueba la reconciliacion reclamada;
- el paso 3 (`IF NOT p_reconciling AND NOT EXISTS (...)`): `NOT NULL` es NULL, el `IF` no entra y no se exige la entrada
  `users.delete` de esta transaccion (A2/N1, 0064).

Resultado: una llamada con NULL borraba una cuenta sin rastro en la auditoria.

### El arreglo

Una guarda al principio del `BEGIN`, antes del paso 0. El resto del cuerpo es el de la 0079, importado (no copiado) y
con la guarda insertada sobre su texto. La envoltura de dos argumentos no se toca: pasa un `false` literal.
"""

from __future__ import annotations

import hashlib
import importlib
from typing import Sequence, Union

from alembic import op

revision: str = "0081_delete_user_not_null"
down_revision: Union[str, None] = "0080_restore_audit_purge"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_RECONCILING_NULL = "ME021"
MESSAGE_RECONCILING_NULL = "delete_user_account: p_reconciling no puede ser NULL (M25 P4)"

_GUARD = """BEGIN
    IF p_reconciling IS NULL THEN
        RAISE EXCEPTION '{MESSAGE_RECONCILING_NULL}' USING ERRCODE = '{SQLSTATE_RECONCILING_NULL}';
    END IF;
    -- 0. Modo reconciliacion"""
_GUARD_ANCHOR = "BEGIN\n    -- 0. Modo reconciliacion"


# sha256 (UTF-8) de `_THREE_ARGUMENT_TEMPLATE` de la 0079, que esta migracion hereda por importacion. Congelarlo evita que
# editar la 0079 cambie en silencio lo que instalan la 0081 y la 0083.
_EXPECTED_0079_TEMPLATE_SHA256 = "9c5df922927e2ac86af3ef9f69c853e633896566835b5e9781358c20f4beb024"


def _previous() -> object:
    # El nombre del modulo empieza por un digito: no se puede escribir en un `import`.
    module = importlib.import_module("melora.migrations.versions.0079_delete_user_reconciling")
    actual = hashlib.sha256(module._THREE_ARGUMENT_TEMPLATE.encode("utf-8")).hexdigest()
    if actual != _EXPECTED_0079_TEMPLATE_SHA256:
        raise RuntimeError(
            f"0081: el cuerpo heredado de la 0079 ha cambiado (sha256 {actual}, esperado {_EXPECTED_0079_TEMPLATE_SHA256}). "
            "Revisa el cambio en la 0079; si es intencionado, actualiza _EXPECTED_0079_TEMPLATE_SHA256 aqui y "
            "_EXPECTED_0081_BODY_SHA256 en la 0083."
        )
    return module


def _function_sql(*, guarded: bool) -> str:
    previous = _previous()
    template = previous._THREE_ARGUMENT_TEMPLATE
    if guarded:
        if template.count(_GUARD_ANCHOR) != 1:
            raise RuntimeError("0081: el cuerpo de la 0079 ya no empieza como se esperaba; la guarda no tiene donde ir")
        template = template.replace(_GUARD_ANCHOR, _GUARD)
    return template.format(
        owner_role=previous._owner_role(),
        MESSAGE_RECONCILING_NULL=MESSAGE_RECONCILING_NULL,
        SQLSTATE_RECONCILING_NULL=SQLSTATE_RECONCILING_NULL,
        MESSAGE_RECONCILIATION_NOT_RUNNING=previous.MESSAGE_RECONCILIATION_NOT_RUNNING,
        SQLSTATE_RECONCILIATION_NOT_RUNNING=previous.SQLSTATE_RECONCILIATION_NOT_RUNNING,
        **_inherited_from_0064(),
    )


def _inherited_from_0064() -> dict[str, str]:
    base = importlib.import_module("melora.migrations.versions.0064_delete_user_account")
    names = ("USER_NOT_FOUND", "LAST_OWNER", "AUDIT_ENTRY_MISSING", "DIGEST_MISSING", "TOMBSTONE_EXISTS",
             "JOURNAL_STATE_MISSING", "DELETE_COUNT")
    values: dict[str, str] = {}
    for name in names:
        values[f"MESSAGE_{name}"] = getattr(base, f"MESSAGE_{name}")
        values[f"SQLSTATE_{name}"] = getattr(base, f"SQLSTATE_{name}")
    return values


# `CREATE OR REPLACE` conserva propietario y permisos (REVOKE/GRANT de la 0079), asi que no se repiten aqui.
def upgrade() -> None:
    op.execute(_function_sql(guarded=True))


def downgrade() -> None:
    op.execute(_function_sql(guarded=False))
