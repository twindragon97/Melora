"""Quita a `melora_app` privilegios de más sobre el expediente de matching.

Revision ID: 0012_matching_privileges
Revises: 0011_matching
Create Date: 2026-10-03

Hallazgo **M11-6** de la auditoría de seguridad de M11, confirmado ejecutando.
La migración `0011` concedió `SELECT, INSERT, UPDATE, DELETE` sobre
`match_resolution` y `match_candidate`, y **`store.py` no ejecuta ni un `DELETE`
ni un `UPDATE` sobre ninguna de las dos**. Eran privilegios sin consumidor.

Importa porque el expediente es el soporte de la invariante 4 del contrato de
matching -- *toda decisión automática debe ser reproducible a partir del desglose
guardado* -- y de la corrección administrativa que llegará en M24a. Es el mismo
razonamiento que llevó a M5b a quitarle `UPDATE` sobre `audit_event`: la
evidencia de una decisión no la puede destruir quien tomó la decisión.

Además, `UPDATE` sin restricción de columnas permitía **reatribuir un expediente
a otro usuario** o dejarlo sin solicitante, que es peor que borrarlo: borrar se
nota, reatribuir no.

### Lo que sí se concede, y por qué

`UPDATE` queda acotado a las tres columnas que M12 va a necesitar para marcar
una tarea como resuelta o descartada. `target_*`, `requested_by_user_id` y el
desglose quedan fuera: una vez escritos, son el registro de lo que se buscó y de
quién lo pidió, y cambiarlos es falsificar la evidencia, no corregirla.

### Lo que esto le deja pendiente a M12 y a la retención

Cuando haya que purgar expedientes viejos, el camino correcto **no** es
devolverle `DELETE` a la aplicación: es una función `SECURITY DEFINER` como
`audit_purge_expired_batch` (migración `0008`), o el rol del worker. Queda dicho
aquí para que ese milestone no lo resuelva abriendo el boquete otra vez, igual
que `0009` lo dejó dicho para M24a.
"""

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0012_matching_privileges"
down_revision: Union[str, None] = "0011_matching"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Lo único que M12 necesitará cambiar de un expediente ya escrito.
_MUTABLE_COLUMNS = ("state", "resolved_by_stage", "updated_at")


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    for table in ("match_resolution", "match_candidate"):
        op.execute(f'REVOKE DELETE ON {table} FROM "{app_role}"')
        op.execute(f'REVOKE UPDATE ON {table} FROM "{app_role}"')

    # `match_candidate` no se modifica nunca: un candidato es lo que el
    # proveedor devolvió y lo que el resolvedor puntuó. Si cambia, es que se
    # está reescribiendo la historia.
    for column in _MUTABLE_COLUMNS:
        op.execute(f'GRANT UPDATE ({column}) ON match_resolution TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    for table in ("match_resolution", "match_candidate"):
        op.execute(f'GRANT UPDATE, DELETE ON {table} TO "{app_role}"')
