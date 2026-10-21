"""Contador de versión de descargas por usuario (M19 S1a, ADR-0027 §2).

Revision ID: 0033_user_download_version
Revises: 0032_bulk_download
Create Date: 2026-10-20

`docs/specifications/m19-realtime.md` §1.1. Cada usuario tiene una fila con un
contador monótono que sube cuando cambia algo de sus descargas; el cliente lo
compara para saber si lo que tiene está viejo. Es estado **privado** del usuario
(cae con la cuenta, CASCADE, D-24).

Esta pieza (S1a) crea la tabla, el alta automática de la fila, el relleno, el
ayudante que sube el contador y el disparador de `job_requester`. Los de
`acquisition_job`, los lotes y `match_resolution` son S1b.

- Las filas las crea **sólo** un disparador `AFTER INSERT ON app_user` (no
  diferido; función `SECURITY DEFINER` endurecida) y el relleno de esta
  migración. El ayudante únicamente hace `UPDATE`.
- `melora_app` tiene **sólo `SELECT` y `DELETE`** (el borrado por el rol de la app
  que pide M24a); `INSERT` y `UPDATE` son exclusivos de los disparadores. El
  worker no tiene nada.
- Toda función: propiedad de `melora_owner`, `SET search_path = pg_catalog,
  pg_temp`, tablas cualificadas con `public.`, `REVOKE ALL ... FROM PUBLIC`
  (como `0007`/`0008`; una función no puede depender del `search_path` de quien
  la llama, `0009` §3). Las de disparador son `SECURITY DEFINER`; el ayudante no
  (se ejecuta con el rol del disparador que lo llama, el propietario) y nadie más
  tiene `EXECUTE`.
- Invariante: ninguna transacción que tenga `app_user ... FOR UPDATE` escribe
  tablas de descargas de otro usuario. El ayudante toma el advisory lock
  `(10, 0)` (`docs/specifications/advisory-lock-keys.md`) y ese orden de bloqueos
  sólo es seguro si se respeta.
- El ajuste local `melora.dv_<uid sin guiones>` es un memo por transacción
  (`set_config(..., true)`), no configuración: evita subir dos veces el contador
  de un usuario. La clave 10 se pide siempre, sin memo (un memo lo puede fijar
  cualquier rol). El aviso `melora_downloads` va con payload vacío.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0033_user_download_version"
down_revision: Union[str, None] = "0032_bulk_download"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NOTIFY_CHANNEL = "melora_downloads"

_CREATE_COUNTER_ROW_FUNCTION = """
CREATE FUNCTION public.melora_dv_create_counter_row() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    INSERT INTO public.user_download_version (user_id) VALUES (NEW.id)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$body$
"""

# No es definer: lo llaman los disparadores definer (que corren como propietario)
# y a nadie más se le da `EXECUTE`. Orden fijado por m19-realtime §1.1.
_BUMP_FUNCTION = f"""
CREATE FUNCTION public.melora_bump_download_version(uid uuid) RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
SET lock_timeout = '5s'
AS $body$
DECLARE
    memo_name text := 'melora.dv_' || replace(uid::text, '-', '');
BEGIN
    IF pg_catalog.current_setting(memo_name, true) = '1' THEN
        RETURN;
    END IF;
    -- Antes de pedir la clave 10: el borrado de un usuario ve su propia
    -- cascada y no debe tomarla (R2-H1).
    IF NOT EXISTS (
        SELECT 1 FROM public.user_download_version WHERE user_id = uid
    ) THEN
        RETURN;
    END IF;
    -- Siempre, sin memo: un ajuste local lo puede fijar cualquier rol y
    -- saltaría la clave. Volver a pedirla en la misma transacción es gratis.
    PERFORM pg_catalog.pg_advisory_xact_lock(10, 0);
    UPDATE public.user_download_version SET version = version + 1 WHERE user_id = uid;
    IF FOUND THEN
        -- Payload vacío: LISTEN no tiene control de privilegios y el uuid
        -- diría a cualquier oyente quién pidió qué.
        PERFORM pg_catalog.pg_notify('{_NOTIFY_CHANNEL}', '');
    END IF;
    PERFORM pg_catalog.set_config(memo_name, '1', true);
END;
$body$
"""

_JOB_REQUESTER_TRIGGER_FUNCTION = """
CREATE FUNCTION public.melora_dv_job_requester_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM public.melora_bump_download_version(OLD.user_id);
    ELSE
        PERFORM public.melora_bump_download_version(NEW.user_id);
    END IF;
    RETURN NULL;
END;
$body$
"""

_FUNCTION_SIGNATURES = (
    "public.melora_dv_create_counter_row()",
    "public.melora_bump_download_version(uuid)",
    "public.melora_dv_job_requester_changed()",
)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.create_table(
        "user_download_version",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )

    op.execute(_CREATE_COUNTER_ROW_FUNCTION)
    op.execute(_BUMP_FUNCTION)
    op.execute(_JOB_REQUESTER_TRIGGER_FUNCTION)
    for signature in _FUNCTION_SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")

    # El disparador de alta existe antes del relleno: un usuario que se cree
    # mientras corre la migración tiene su fila por una de las dos vías.
    op.execute(
        "CREATE TRIGGER trg_app_user_download_version AFTER INSERT ON public.app_user "
        "FOR EACH ROW EXECUTE FUNCTION public.melora_dv_create_counter_row()"
    )
    op.execute(
        "INSERT INTO public.user_download_version (user_id) "
        "SELECT id FROM public.app_user ON CONFLICT DO NOTHING"
    )

    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_job_requester_download_version "
        "AFTER INSERT OR UPDATE OR DELETE ON public.job_requester "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.melora_dv_job_requester_changed()"
    )

    # Sólo lectura y borrado: INSERT/UPDATE son de los disparadores. El worker
    # no recibe nada.
    op.execute(f'GRANT SELECT, DELETE ON public.user_download_version TO "{app_role}"')


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_job_requester_download_version ON public.job_requester")
    op.execute("DROP TRIGGER trg_app_user_download_version ON public.app_user")
    for signature in reversed(_FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_table("user_download_version")
