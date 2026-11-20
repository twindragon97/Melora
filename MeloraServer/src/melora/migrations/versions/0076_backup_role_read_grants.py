"""M25 P2: `melora_backup` puede leer toda la base para volcarla.

Revision ID: 0076_backup_role_read_grants
Revises: 0075_security_journal_hardening

ADR-0044. El rol `melora_backup` (login, sin superusuario, sin `createrole`, sin `bypassrls`, fuera de
`pg_read_all_data`) existe ya en el cluster y, antes de esta migracion, no lee nada.

- Los dos primeros `GRANT` cubren lo que existe hoy en `public`: todas las tablas y todas las secuencias.
- Los dos `ALTER DEFAULT PRIVILEGES` son los que impiden que la copia se degrade en silencio. Un `GRANT ... ON ALL
  TABLES` solo alcanza a las tablas que existen en el momento de ejecutarse; una tabla que anada una migracion
  futura nacera sin permiso para `melora_backup` y `pg_dump` fallaria (o, peor, una copia quedaria incompleta) sin
  que nadie se acuerde de conceder nada. Los privilegios por omision hacen que toda tabla o secuencia creada por
  `melora_owner` (quien ejecuta las migraciones) quede legible desde su creacion. Por eso no bastan los dos primeros.
- Es estricta a proposito: no hay rama «si el rol existe». Si `melora_backup` faltara, el `GRANT` falla con un error
  ruidoso. Saltarse la concesion produciria copias incompletas y dejaria verde una bateria de integracion que nunca
  ejecuto la rama.
- Solo `SELECT`: ni `INSERT`/`UPDATE`/`DELETE` ni `USAGE` sobre secuencias.
- El `downgrade` revoca las cuatro cosas, incluidos los privilegios por omision: olvidarlos dejaria una concesion
  invisible (no aparece en los permisos de ninguna tabla existente) que reaparece en la siguiente tabla que se cree.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0076_backup_role_read_grants"
down_revision: Union[str, None] = "0075_security_journal_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO melora_backup")
    op.execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO melora_backup")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner IN SCHEMA public GRANT SELECT ON TABLES TO melora_backup"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner IN SCHEMA public GRANT SELECT ON SEQUENCES TO melora_backup"
    )


def downgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner IN SCHEMA public REVOKE SELECT ON SEQUENCES FROM melora_backup"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE melora_owner IN SCHEMA public REVOKE SELECT ON TABLES FROM melora_backup"
    )
    op.execute("REVOKE SELECT ON ALL SEQUENCES IN SCHEMA public FROM melora_backup")
    op.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM melora_backup")
