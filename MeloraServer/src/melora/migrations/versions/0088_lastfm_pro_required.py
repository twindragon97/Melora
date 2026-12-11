"""Estado de instancia "Last.fm exige Pro" y marca de reconciliacion de likes.

Revision ID: 0088_lastfm_pro_required
Revises: 0087_credential_state_and_kind

### Que falta

Last.fm devuelve el error 33 en las lecturas cuando el dueno de la clave de API no tiene Pro. Ese estado no es una
parada (`stop_reason`) ni un disyuntor (`rate_limited_until`): no se arregla con `clear-stop` ni esperando, y no debe
frenar el scrobbling ni el now playing. Necesita su propio estado en la fila unica `lastfm_instance_state`.

### Columnas (las tres nullable, sin valor por defecto)

- `pro_required_since`: instante en que se detecto el 33; `NULL` si no hay aviso.
- `pro_probe_due_at`: cuando toca la siguiente sonda; `NULL` si no hay aviso.
- `love_reconcile_requested_at`: marca duradera que pide una pasada de reconciliacion de likes. Dos procesos
  distintos (la sonda del worker y el Test de la API) pueden limpiar el estado Pro, asi que el disparo no puede ser
  una llamada en memoria.

`CHECK ((pro_required_since IS NULL) = (pro_probe_due_at IS NULL))`: las dos columnas del aviso van siempre juntas.

### Siembra

`love_reconcile_requested_at = now()` en la fila `id = 1`, una sola vez. Cubre el caso de que el dueno de la clave
pague Pro antes de desplegar: entonces el estado Pro nunca se marca ni se limpia, y sin la siembra lo perdido desde el
1 de diciembre no se reconciliaria nunca.

### Permisos

Sin `GRANT`: la 0045 da `SELECT, UPDATE` de tabla sobre `lastfm_instance_state` a `melora_app` y al worker, y eso
cubre las columnas nuevas.

### Idempotencia y downgrade

`ADD COLUMN IF NOT EXISTS` y `DROP CONSTRAINT IF EXISTS` antes de `ADD CONSTRAINT`, porque la autorreparacion de la
restauracion puede reaplicar la cabeza. El `downgrade` quita el CHECK y las tres columnas.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0088_lastfm_pro_required"
down_revision: Union[str, None] = "0087_credential_state_and_kind"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK_NAME = "ck_lastfm_instance_state_pro_pair"


def upgrade() -> None:
    op.execute("ALTER TABLE lastfm_instance_state ADD COLUMN IF NOT EXISTS pro_required_since timestamptz NULL")
    op.execute("ALTER TABLE lastfm_instance_state ADD COLUMN IF NOT EXISTS pro_probe_due_at timestamptz NULL")
    op.execute(
        "ALTER TABLE lastfm_instance_state ADD COLUMN IF NOT EXISTS love_reconcile_requested_at timestamptz NULL"
    )
    op.execute(f"ALTER TABLE lastfm_instance_state DROP CONSTRAINT IF EXISTS {_CHECK_NAME}")
    op.execute(
        f"ALTER TABLE lastfm_instance_state ADD CONSTRAINT {_CHECK_NAME} "
        "CHECK ((pro_required_since IS NULL) = (pro_probe_due_at IS NULL))"
    )
    op.execute("UPDATE lastfm_instance_state SET love_reconcile_requested_at = now() WHERE id = 1")


def downgrade() -> None:
    op.execute(f"ALTER TABLE lastfm_instance_state DROP CONSTRAINT IF EXISTS {_CHECK_NAME}")
    op.execute("ALTER TABLE lastfm_instance_state DROP COLUMN IF EXISTS love_reconcile_requested_at")
    op.execute("ALTER TABLE lastfm_instance_state DROP COLUMN IF EXISTS pro_probe_due_at")
    op.execute("ALTER TABLE lastfm_instance_state DROP COLUMN IF EXISTS pro_required_since")
