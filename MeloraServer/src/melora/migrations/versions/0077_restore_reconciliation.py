"""M25 P4-0: `restore_reconciliation`, la fila unica con la que se reclama y se sigue una reconciliacion.

Revision ID: 0077_restore_reconciliation
Revises: 0076_backup_role_read_grants

ADR-0004 §8.3 (senal S3) y §8.4 (pasos 0 y 8). Tras restaurar una copia, `api` reconcilia la base con el
almacen de media antes de servir. Esta tabla es el estado de esa reconciliacion y la ficha de exclusion entre
replicas de `api`: se reclama con `SELECT ... FOR UPDATE` (`state = 'running'`, `claimed_by`, `lease_expires_at`
renovado por heartbeat) y cada transaccion de los pasos 3 a 6 vuelve a bloquearla y comprueba `claimed_by`.

**Fila unica impuesta por el esquema.** Se sigue el patron que ya existe en el proyecto (`lastfm_instance_state`
en 0045, `acquisition_scheduler` en 0035): `id smallint PRIMARY KEY DEFAULT 1` mas `CHECK (id = 1)`. Con la clave
primaria no puede haber dos filas con `id = 1`, y con el `CHECK` no puede haber ninguna con otro `id`.

**Sembrada aqui con `state = 'idle'`**: asi ningun lector trata «no hay fila» como un estado mas. Es estado de
instancia: **no referencia `app_user`**, no hay nada por usuario.

Campos:
- `state`: `idle`, `pending`, `running`, `failed`. S3 cierra la compuerta en `pending`, `running` y `failed`.
- `claimed_by`, `lease_expires_at`: quien la tiene y hasta cuando; los dos nulos o los dos presentes. `running`
  exige reclamacion.
- `heartbeat_at`: ultimo latido del propietario, para diagnostico (la caducidad la decide `lease_expires_at`).
- `last_reconciled_at`: nulo hasta la primera reconciliacion cerrada (paso 8).
- `failed_step`, `error_code`: paso en que fallo y codigo de error. Presentes si y solo si `state = 'failed'`.
  `error_code` es un CODIGO cerrado (p. ej. `media_missing`), nunca un mensaje de excepcion: no puede llevar
  correos, rutas de usuario ni ningun dato personal. **Y lo impone un `CHECK` de forma**, no un comentario: el
  camino natural de un `except` es guardar `str(error)`, y eso aqui no entra.

Permisos **tal como los dejo esta migracion**: la app (el rol **configurado**, `db_app.user`) lee y actualiza.
`melora_worker` no recibe nada.

Sobre el nombre del rol: no hay norma del proyecto que obligue a escribirlo literal. Medido sobre 86 migraciones,
59 resuelven el rol con `validate_role_name(load_settings().db_app.user)` y 6 ejecutan un literal (0067, 0068,
0069, 0076, 0077 y 0084). De esas, esta era la unica asimetrica: su pareja de revocacion (0082) revoca al rol
configurado, asi que con otro nombre configurado el `UPDATE` quedaba concedido a `melora_app`. Por eso aqui se
resuelve el configurado. `melora_backup` la lee por los privilegios por
omision de 0076.

OJO, esto ya no es el estado final y la migracion no se edita: la enmienda de ADR-0004 §8.4 (M25 P4) decidio que la
reconciliacion la ejecuta el **propietario** y no `melora_app`, porque con este `UPDATE` la propia aplicacion podia
ponerse en `running` y saltarse la guarda de las funciones privilegiadas. El `UPDATE` de `melora_app` se revoca en
una migracion posterior; el `SELECT` se queda, porque la compuerta de ADR-0010 §3.3 se evalua en servicio.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0077_restore_reconciliation"
down_revision: Union[str, None] = "0076_backup_role_read_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RESTORE_RECONCILIATION_STATES = ("idle", "pending", "running", "failed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    op.create_table(
        "restore_reconciliation",
        sa.Column("id", sa.SmallInteger(), primary_key=True, server_default="1"),
        sa.Column("state", sa.Text(), nullable=False, server_default="idle"),
        sa.Column("claimed_by", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_step", sa.SmallInteger(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_restore_reconciliation_single_row"),
        sa.CheckConstraint(
            _in_list("state", _RESTORE_RECONCILIATION_STATES),
            name="ck_restore_reconciliation_state",
        ),
        sa.CheckConstraint(
            "(claimed_by IS NULL) = (lease_expires_at IS NULL)",
            name="ck_restore_reconciliation_claim_pair",
        ),
        sa.CheckConstraint(
            "state <> 'running' OR claimed_by IS NOT NULL",
            name="ck_restore_reconciliation_running_claimed",
        ),
        sa.CheckConstraint(
            "(state = 'failed') = (failed_step IS NOT NULL AND error_code IS NOT NULL) "
            "AND (failed_step IS NULL) = (error_code IS NULL)",
            name="ck_restore_reconciliation_failure_pair",
        ),
        # Que `error_code` sea un CODIGO y no un mensaje lo prometia solo un comentario, y una promesa que
        # ninguna regla vigila es una promesa que algun dia se incumple: el camino natural de un `except` es
        # guardar `str(error)`, que puede llevar un correo, una ruta o una consulta. Aqui se exige la FORMA
        # --minusculas, digitos y guion bajo, hasta 64-- en vez de enumerar los codigos, que P4 todavia no ha
        # fijado. Un mensaje de excepcion no la cumple: lleva espacios, dos puntos o comillas.
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{0,63}$'",
            name="ck_restore_reconciliation_error_code_shape",
        ),
    )
    op.execute("INSERT INTO restore_reconciliation (id, state) VALUES (1, 'idle')")
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(f'GRANT SELECT, UPDATE ON public.restore_reconciliation TO "{app_role}"')


def downgrade() -> None:
    # Los privilegios de tabla caen con ella.
    op.drop_table("restore_reconciliation")
