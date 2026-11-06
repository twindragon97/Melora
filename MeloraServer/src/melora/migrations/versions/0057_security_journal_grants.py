"""Endurece los permisos de `security_journal_state` (M24a-1a F4, hallazgo B3 de la auditoria).

Revision ID: 0057_security_journal_grants
Revises: 0056_security_journal
Create Date: 2026-11-06

La 0056 concedia de mas a `melora_app` y una migracion comitida no se edita, asi que el arreglo va en esta.

- `INSERT` sobra: la fila de estado es unica (`ck_security_journal_state_single_row`) y la crea la 0056.
- `UPDATE (journal_generation)` dejaba que una API comprometida **bajase** el contador, con lo que el siguiente
  `stage` reutilizaria una `generation` ya usada y chocaria con la clave primaria de `security_journal_entry`:
  una denegacion de servicio en todas las operaciones de seguridad. El disparador solo admite que suba, y deja
  `id` e `instance_id` fijos aunque algun dia se amplie la concesion por columnas.

### Funcion `SECURITY DEFINER`

Misma norma que la 0055: `search_path` fijo a `pg_catalog, pg_temp`, todo calificado `public.`, `EXECUTE` fuera de
`PUBLIC`. La funcion solo mira `OLD` y `NEW`, pero se mantiene el patron para que no haya dos formas de escribirlas.

### Codigos de error estables

Constantes de modulo; la prueba de integracion las importa. Clase `ME` de M24a, siguiendo a `ME001..ME004` de la 0055.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0057_security_journal_grants"
down_revision: Union[str, None] = "0056_security_journal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_GENERATION_DECREASED = "ME005"
SQLSTATE_STATE_IMMUTABLE = "ME006"

MESSAGE_GENERATION_DECREASED = "security_journal_state.journal_generation solo puede subir (M24a B3)"
MESSAGE_STATE_IMMUTABLE = "security_journal_state.id e instance_id son inmutables (M24a B3)"

_FUNCTION_NAME = "security_journal_state_guard"
_TRIGGER_NAME = "trg_security_journal_state_guard"

_GUARD_FUNCTION = f"""
CREATE FUNCTION public.{_FUNCTION_NAME}() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.instance_id IS DISTINCT FROM OLD.instance_id THEN
        RAISE EXCEPTION '{MESSAGE_STATE_IMMUTABLE}'
            USING ERRCODE = '{SQLSTATE_STATE_IMMUTABLE}';
    END IF;
    IF NEW.journal_generation < OLD.journal_generation THEN
        RAISE EXCEPTION '{MESSAGE_GENERATION_DECREASED}'
            USING ERRCODE = '{SQLSTATE_GENERATION_DECREASED}';
    END IF;
    RETURN NEW;
END;
$body$
"""

_REVOKE_EXECUTE = f"REVOKE ALL ON FUNCTION public.{_FUNCTION_NAME}() FROM PUBLIC"

_CREATE_TRIGGER = (
    f"CREATE TRIGGER {_TRIGGER_NAME} "
    "BEFORE UPDATE ON public.security_journal_state "
    f"FOR EACH ROW EXECUTE FUNCTION public.{_FUNCTION_NAME}()"
)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'REVOKE INSERT ON public.security_journal_state FROM "{app_role}"')
    op.execute(_GUARD_FUNCTION)
    op.execute(_REVOKE_EXECUTE)
    op.execute(_CREATE_TRIGGER)


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f"DROP TRIGGER {_TRIGGER_NAME} ON public.security_journal_state")
    op.execute(f"DROP FUNCTION public.{_FUNCTION_NAME}()")
    op.execute(f'GRANT INSERT ON public.security_journal_state TO "{app_role}"')
