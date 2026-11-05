"""Función de purga de los datos de «loved» de un usuario (M22b S8-1).

Revision ID: 0050_loved_purge_function
Revises: 0049_loved_duration_grants
Create Date: 2026-11-05

`docs/specifications/m22b-s8-purge.md` §1.3 y §1.3.1.

`lastfm_loved_purge_user(target_user)` es `SECURITY DEFINER` (patrón de `0008`; nota de
`0012_matching_privileges.py`): el worker no tiene `DELETE` sobre `lastfm_loved_item` ni
`lastfm_loved_sync`, ni ningún permiso sobre `match_resolution`, y la aplicación sólo puede
actualizar columnas de ésta. La función es la única capacidad que se les concede:
1. borra los ítems del usuario (con o sin `like_outcome`);
2. caduca sus expedientes `loved_sync` abiertos y sin pista (`failure_kind` nulo por el CHECK
   de 0011);
3. borra su fila de sync.
Devuelve los tres recuentos. Cada sentencia toma instantánea propia (función VOLATILE).

Además, `SELECT (user_id)` sobre `lastfm_loved_sync` para el worker: la detección de la gracia
vencida tiene que ver a quien sólo tiene datos de loved.

Downgrade: revoca ambas concesiones y suelta la función.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0050_loved_purge_function"
down_revision: Union[str, None] = "0049_loved_duration_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CREATE_FUNCTION = """
CREATE FUNCTION lastfm_loved_purge_user(target_user uuid)
RETURNS TABLE (items integer, syncs integer, cases integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF target_user IS NULL THEN
        RAISE EXCEPTION 'lastfm_loved_purge_user: target_user must not be null';
    END IF;

    DELETE FROM lastfm_loved_item WHERE user_id = target_user;
    GET DIAGNOSTICS items = ROW_COUNT;

    UPDATE match_resolution
       SET state = 'expired', failure_kind = NULL, updated_at = now()
     WHERE requested_by_user_id = target_user
       AND request_kind = 'loved_sync'
       AND track_id IS NULL
       AND state IN ('queued', 'needs_choice', 'transient_failure');
    GET DIAGNOSTICS cases = ROW_COUNT;

    DELETE FROM lastfm_loved_sync WHERE user_id = target_user;
    GET DIAGNOSTICS syncs = ROW_COUNT;

    RETURN NEXT;
END;
$$
"""


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.execute(_CREATE_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION lastfm_loved_purge_user(uuid) FROM PUBLIC")
    op.execute(
        f'GRANT EXECUTE ON FUNCTION lastfm_loved_purge_user(uuid) TO "{app_role}", "{worker_role}"'
    )
    op.execute(f'GRANT SELECT (user_id) ON lastfm_loved_sync TO "{worker_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.execute(f'REVOKE SELECT (user_id) ON lastfm_loved_sync FROM "{worker_role}"')
    op.execute(
        f'REVOKE EXECUTE ON FUNCTION lastfm_loved_purge_user(uuid) FROM "{app_role}", "{worker_role}"'
    )
    op.execute("DROP FUNCTION lastfm_loved_purge_user(uuid)")
