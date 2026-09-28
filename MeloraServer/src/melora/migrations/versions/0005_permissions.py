"""Permisos por usuario, versión de permisos e identificador de dispositivo.

Revision ID: 0005_permissions
Revises: 0004_sessions
Create Date: 2026-09-28

`docs/specifications/m5-bootstrap-permissions.md` §2. Es el paso 2 del §9 de
esa especificación: solo el esquema. Quien resuelve los permisos vive en
`identity/permissions.py`, y quien los sirve es `GET /api/v1/me/bootstrap`.

### `app_user.permissions_version` (§2.1)

ADR-0006 §1 regla 2 lo exige "para invalidar cachés". **No tiene consumidor en
M5 y se crea igual**: no hay caché de sesiones en proceso (limitación 1 de M4)
ni canal de eventos (`account.permissions_changed` es M19). Se adelanta porque
añadirlo después obligaría a migrar una tabla ya viva y a cambiar el contrato
de `/me/bootstrap`, mientras que crearlo vacío hoy no cuesta nada.

### `user_permission_grant` (§2.2)

ADR-0006 §1 regla 2: las excepciones individuales son **concesiones y
revocaciones sobre el paquete del rol**, no una lista de permisos efectivos.
Esa distinción es el motivo de que esta tabla guarde una fila por *excepción*:

- Los permisos efectivos **no se persisten**, se resuelven en cada lectura a
  partir del paquete del rol y estas excepciones (§3).
- Persistirlos obligaría a reescribir cada fila de cada usuario al cambiar un
  paquete de rol, y un duplicado que hay que mantener sincronizado a mano es
  exactamente la clase de dato que se desincroniza en silencio. Un usuario con
  permisos obsoletos no da error: da acceso de más o de menos, callando.

`granted = false` **retira** algo que el rol sí concede. D-35 nombra el único
caso real hoy: `downloads.request` es "concedible y retirable individualmente".

**M5 no crea ningún escritor de esta tabla.** El esquema se adelanta; la
interfaz para conceder y retirar es M24a. Es la misma decisión que M4 tomó con
`refresh_token`, cuyo escritor real llegó en un encargo posterior.

### `session.device_id` (§2.3, D-96)

Identificador aleatorio que genera el **cliente** en su primer arranque. No se
deriva de nada del aparato: la propuesta de usar la dirección MAC se descartó
por escrito (`docs/discovery/open-questions.md` D-96) porque Android e iOS no
la dan, porque hay una por interfaz y se aleatoriza por red —produciría *más*
duplicados—, y porque es un identificador de hardware rastreable que ADR-0006
§5 excluye por principio.

**Anulable por obligación**: un cliente que no lo mande crea una sesión sin él
y no revoca nada. ADR-0011 §5 prohíbe convertir un campo opcional en
obligatorio dentro de una mayor de API.

El índice es sobre `(user_id, device_id)` y **no sobre `device_id` solo**. Con
la clave simple, dos usuarios del mismo PC se expulsarían mutuamente al entrar,
que en un servidor doméstico compartido —el caso de uso del producto— es un
fallo de aislamiento multiusuario, no una molestia.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0005_permissions"
down_revision: Union[str, None] = "0004_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "app_user",
        sa.Column(
            "permissions_version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )

    op.create_table(
        "user_permission_grant",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("permission", sa.Text(), primary_key=True),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.add_column("session", sa.Column("device_id", sa.Text(), nullable=True))
    # Parcial sobre las sesiones vivas: la consulta que importa es "¿tiene
    # este usuario una sesión viva en este mismo aparato?", y responderla
    # recorriendo también las revocadas sería más caro cada vez que alguien
    # inicia sesión. No es único: dos sesiones vivas del mismo aparato son un
    # estado transitorio legítimo mientras la revocación de la anterior ocurre
    # dentro de la misma transacción del login.
    op.execute(
        "CREATE INDEX ix_session_user_device ON session (user_id, device_id) "
        "WHERE revoked_at IS NULL AND device_id IS NOT NULL"
    )

    app_role = validate_role_name(load_settings().db_app.user)
    # Solo lectura: en M5 nadie escribe concesiones (§2.2). El día que M24a
    # necesite escribirlas, su propia migración ampliará esto -- conceder hoy
    # una escritura que ningún código usa es privilegio sin consumidor.
    op.execute(f'GRANT SELECT ON user_permission_grant TO "{app_role}"')
    # Deliberadamente sin ninguna concesión para melora_worker (ADR-0004
    # §7.1), y con prueba de que no puede ni leerla.


def downgrade() -> None:
    op.execute("DROP INDEX ix_session_user_device")
    op.drop_column("session", "device_id")
    op.drop_table("user_permission_grant")
    op.drop_column("app_user", "permissions_version")
