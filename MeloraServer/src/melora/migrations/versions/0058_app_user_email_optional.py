"""`app_user.email` pasa a ser opcional (M24a-1b S1, ADR-0039 §5, D-331.4).

Revision ID: 0058_app_user_email_optional
Revises: 0057_security_journal_grants
Create Date: 2026-11-07

La unicidad ya existe: la 0002 crea `ux_app_user_email` sobre `lower(email)`, y un indice unico admite
cualquier numero de `NULL`. Por eso solo se quita el `NOT NULL`; no se toca el indice.

### Downgrade

Vuelve a exigir `NOT NULL`. **Falla** (Postgres 23502) si alguna cuenta se quedo sin correo: no se inventa un
valor para rellenarlo, porque un correo falso colisionaria con el indice unico o apuntaria a un tercero. Quien
necesite bajar de version debe darles antes un correo.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0058_app_user_email_optional"
down_revision: Union[str, None] = "0057_security_journal_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE app_user ALTER COLUMN email DROP NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE app_user ALTER COLUMN email SET NOT NULL")
