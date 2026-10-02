"""Guarda un valor que demuestra que la clave maestra es la misma de siempre.

Revision ID: 0010_keyring_check
Revises: 0009_audit_guard_hardening
Create Date: 2026-10-02

Hallazgo SEC-F4 de la auditoría de M5b. El fallo cerrado de D-91 se dispara
cuando la clave maestra **falta**; no cuando es **otra**. Restaurar un backup en
un anfitrión nuevo y poner cualquier base64 de 32 bytes en `MELORA_SECRET_KEY`
arrancaba con toda normalidad: `key_versions_in_use - keyring.versions` es vacío
mientras el llavero tenga la versión 1, sin comprobar que sea *esa* versión 1.

Con la clave equivocada, `compute_subject_digest` produce digests que no
coinciden con ningún `user_tombstone`, así que la seudonimización tras restaurar
(ADR-0006 §13.4) acuñaría un seudónimo **nuevo** para la misma persona --
rompiendo la estabilidad que §13.3 promete -- y cualquier cifrado futuro
quedaría indescifrable. Es el mismo desastre que D-91 evita, un paso al lado, y
silencioso en vez de ruidoso.

La tabla guarda, por versión de clave, un HMAC de una etiqueta fija bajo la
subclave de `MISC` (`platform/keyring.py::check_value`). No revela nada de la
clave y no sirve para derivar nada. Vive en la base de datos porque la base es
lo que se restaura: una marca junto al llavero desaparecería con él, que es el
caso que hay que detectar -- el mismo razonamiento que la señal de
`read_versions_in_use`.

Una fila por versión, y no una sola: ADR-0006 §10 prohíbe retirar una versión
mientras un `user_tombstone.digest_key_version` la referencie, así que cuando
llegue la rotación (M13/M21) conviven varias y cada una necesita la suya.

**Privilegios.** La escribe y la lee el propietario, que es quien corre el
arranque. `melora_app` solo la **lee**: con `UPDATE` o `INSERT`, una aplicación
comprometida podría reescribir el valor para legitimar una clave cambiada, que
es precisamente lo que esta tabla existe para impedir. Misma lección que la
migración `0009`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0010_keyring_check"
down_revision: Union[str, None] = "0009_audit_guard_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK_VALUE_LENGTH_BYTES = 32


def upgrade() -> None:
    op.create_table(
        "keyring_check",
        sa.Column("key_version", sa.Integer(), primary_key=True),
        sa.Column("check_value", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("key_version >= 1", name="ck_keyring_check_version"),
        sa.CheckConstraint(
            f"octet_length(check_value) = {_CHECK_VALUE_LENGTH_BYTES}",
            name="ck_keyring_check_value_length",
        ),
    )

    app_role = validate_role_name(load_settings().db_app.user)
    # Solo lectura: ver el docstring.
    op.execute(f'GRANT SELECT ON keyring_check TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("keyring_check")
