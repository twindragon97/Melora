"""`delete_user_account(uuid, text, boolean)` no inserta tombstone en modo reconciliacion (M25 P4, ronda dos, M1-c).

Revision ID: 0083_reconciling_no_insert
Revises: 0082_revoke_app_reconcile

### El defecto

El paso 5 de la 0079 insertaba, en reconciliacion, `INSERT ... ON CONFLICT (subject_digest) DO NOTHING` con el digest
guardado en `app_user`. `user_tombstone` tiene DOS unicos: `subject_digest` y `pseudonym`.

- Digest guardado igual al del tombstone del diario: el `ON CONFLICT` protege al del diario.
- Digest guardado distinto (el caso de M1: el relleno deja la version activa de hoy y el tombstone lleva la de
  entonces): no hay conflicto por digest y el `INSERT` choca con el unico del seudonimo, SQLSTATE 23505, en cada
  arranque.
- Y ademas fabricaba un tombstone (id nuevo, `now()`) si no habia ninguno, en vez de fallar.

### El arreglo

En reconciliacion la funcion no inserta nada: exige que ya exista un tombstone con `p_pseudonym` (el paso 3 de la
reconciliacion lo insertó por `restore_journal_tombstone`, que recibe el digest como parametro y es el escritor
correcto) y, si no existe, falla cerrado con `ME022`. El seudonimo basta como llave porque es UNIQUE. La rama normal
no se toca.

La guarda de `v_digest IS NULL` (paso 4) se queda tambien en reconciliacion: ya no tiene que ver con el tombstone, es una
asercion de que la identidad esta bien formada antes de borrarla; quitarla aflojaria una comprobacion sin ganar nada.

Se parte del cuerpo de la 0081 (que lleva la guarda de `p_reconciling IS NULL`, F2), no del de la 0079. Sin `GRANT`:
`CREATE OR REPLACE` conserva propietario y permisos, y `melora_app` debe seguir sin `EXECUTE` (0082).
"""

from __future__ import annotations

import hashlib
import importlib
from typing import Sequence, Union

from alembic import op

revision: str = "0083_reconciling_no_insert"
down_revision: Union[str, None] = "0082_revoke_app_reconcile"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_TOMBSTONE_NOT_RESTORED = "ME022"
MESSAGE_TOMBSTONE_NOT_RESTORED = "delete_user_account: la reconciliacion exige el tombstone del diario ya restaurado (M25 P4)"

# sha256 (UTF-8) del cuerpo de la 0081: plantilla de la 0079 con la guarda de la 0081 ya insertada, antes del arreglo
# de esta migracion. Congelado para que editar la 0079 o la 0081 no cambie en silencio lo que se instala aqui.
_EXPECTED_0081_BODY_SHA256 = "54317edf05ca6ffa6f4691c219d94733bef4e16b4955222b98d639e5a685802b"

_RECONCILING_BRANCH_ANCHOR = """    -- 5. Tombstone. Normal: nuevo, y falla si ya existe. Reconciliacion: el del diario ya esta restaurado y se
    -- conserva (con su seudonimo original); si por lo que fuera no estuviera, se inserta.
    IF p_reconciling THEN
        INSERT INTO public.user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at)
        VALUES (v_tombstone_id, v_digest, v_digest_key_version, p_pseudonym, pg_catalog.now())
        ON CONFLICT (subject_digest) DO NOTHING;
    ELSE"""
# El comentario se corrige junto con el codigo: en la 0079 y la 0081 la rama si inserta, y alli el texto es cierto.
_RECONCILING_BRANCH = """    -- 5. Tombstone. Normal: nuevo, y falla si ya existe. Reconciliacion: el del diario ya esta restaurado y se
    -- conserva (con su seudonimo original); la funcion no inserta nada y, si no existe uno con p_pseudonym,
    -- falla cerrado con ME022.
    IF p_reconciling THEN
        IF NOT EXISTS (SELECT 1 FROM public.user_tombstone AS t WHERE t.pseudonym = p_pseudonym) THEN
            RAISE EXCEPTION '{MESSAGE_TOMBSTONE_NOT_RESTORED}' USING ERRCODE = '{SQLSTATE_TOMBSTONE_NOT_RESTORED}';
        END IF;
    ELSE"""


def _function_sql(*, fixed: bool) -> str:
    # El nombre del modulo empieza por un digito: no se puede escribir en un `import`.
    base = importlib.import_module("melora.migrations.versions.0081_delete_user_reconciling_not_null")
    previous = importlib.import_module("melora.migrations.versions.0079_delete_user_reconciling")
    template = previous._THREE_ARGUMENT_TEMPLATE
    guard = base._GUARD_ANCHOR
    if template.count(guard) != 1:
        raise RuntimeError("0083: el cuerpo de la 0079 ya no empieza como se esperaba; la guarda de la 0081 no tiene donde ir")
    template = template.replace(guard, base._GUARD)
    actual = hashlib.sha256(template.encode("utf-8")).hexdigest()
    if actual != _EXPECTED_0081_BODY_SHA256:
        raise RuntimeError(
            f"0083: el cuerpo heredado de la 0081 ha cambiado (sha256 {actual}, esperado {_EXPECTED_0081_BODY_SHA256}). "
            "Revisa el cambio en la 0079 o la 0081; si es intencionado, actualiza _EXPECTED_0081_BODY_SHA256 aqui."
        )
    if fixed:
        if template.count(_RECONCILING_BRANCH_ANCHOR) != 1:
            raise RuntimeError("0083: el paso 5 de la 0079 ya no es como se esperaba; el arreglo no tiene donde ir")
        template = template.replace(_RECONCILING_BRANCH_ANCHOR, _RECONCILING_BRANCH)
    return template.format(
        owner_role=previous._owner_role(),
        MESSAGE_RECONCILING_NULL=base.MESSAGE_RECONCILING_NULL,
        SQLSTATE_RECONCILING_NULL=base.SQLSTATE_RECONCILING_NULL,
        MESSAGE_TOMBSTONE_NOT_RESTORED=MESSAGE_TOMBSTONE_NOT_RESTORED,
        SQLSTATE_TOMBSTONE_NOT_RESTORED=SQLSTATE_TOMBSTONE_NOT_RESTORED,
        MESSAGE_RECONCILIATION_NOT_RUNNING=previous.MESSAGE_RECONCILIATION_NOT_RUNNING,
        SQLSTATE_RECONCILIATION_NOT_RUNNING=previous.SQLSTATE_RECONCILIATION_NOT_RUNNING,
        **base._inherited_from_0064(),
    )


def upgrade() -> None:
    op.execute(_function_sql(fixed=True))


def downgrade() -> None:
    op.execute(_function_sql(fixed=False))
