"""Endurece el espejo del diario de seguridad (M25 P1, ADR-0044 §6.3; R-1, R-2, R-3 de `m24a-review-audit.md`).

Revision ID: 0075_security_journal_hardening
Revises: 0074_catalog_merge_artists
Create Date: 2026-11-19

Tres disparadores cierran, **para todos los roles** (tambien `melora_owner`, que es propietario pero no desactiva
nada; ADR-0044 §6.3 prohibe cualquier excepcion por rol), el **orden** de las lineas, los **huecos** en la
generacion, la **retroactividad** (insertar con una generacion que no es la actual) y la **reescritura** de lineas ya
volcadas. Lo que **no** pueden cerrar es que una linea **nueva** en la cola sea indistinguible de una legitima:
`melora_app` es el escritor legitimo y firmarla exigiria material que la aplicacion no tiene.

- R-1: `security_journal_state.journal_generation` solo sube **exactamente +1**. Sustituye el cuerpo de la funcion de
  la 0057 (que solo impedia bajar) conservando su nombre, su disparador y `ME005` para el descenso.
- R-2: todo `INSERT` en `security_journal_entry` exige `generation = journal_generation` y `journaled_at IS NULL`.
- R-3: el `UPDATE` de una linea solo admite el paso `journaled_at` NULL -> valor, sin cambiar ninguna otra columna.

La reconciliacion de restauracion (M25) cumple los tres reproduciendo generacion a generacion: subida +1, `INSERT`
con `journaled_at NULL` y `UPDATE` a valor, todo en una transaccion.

### Downgrade

`downgrade` retira las **tres** protecciones (los dos disparadores nuevos y la comprobacion de +1 del contador). No
se ejecuta en una instancia en servicio: ningun camino automatico lo llama.

### Codigos de error estables

Constantes de modulo; la prueba de integracion las importa. Continuan la clase `ME` (la ultima en uso era `ME013`).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0075_security_journal_hardening"
down_revision: Union[str, None] = "0074_catalog_merge_artists"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_GENERATION_DECREASED = "ME005"
SQLSTATE_STATE_IMMUTABLE = "ME006"
SQLSTATE_GENERATION_NOT_PLUS_ONE = "ME014"
SQLSTATE_ENTRY_NOT_NEXT_PENDING = "ME015"
SQLSTATE_JOURNALED_AT_TRANSITION = "ME016"
SQLSTATE_ENTRY_OTHER_COLUMN_CHANGED = "ME017"

MESSAGE_GENERATION_DECREASED = "security_journal_state.journal_generation solo puede subir (M24a B3)"
MESSAGE_STATE_IMMUTABLE = "security_journal_state.id e instance_id son inmutables (M24a B3)"
MESSAGE_GENERATION_NOT_PLUS_ONE = "security_journal_state.journal_generation solo puede subir exactamente +1 (M25 R-1)"
MESSAGE_ENTRY_NOT_NEXT_PENDING = (
    "security_journal_entry solo admite INSERT con generation = journal_generation y journaled_at NULL (M25 R-2)"
)
MESSAGE_JOURNALED_AT_TRANSITION = "security_journal_entry.journaled_at solo puede pasar de NULL a un valor (M25 R-3)"
MESSAGE_ENTRY_OTHER_COLUMN_CHANGED = (
    "security_journal_entry solo admite cambiar journaled_at; ninguna otra columna (M25 R-3)"
)

_STATE_FUNCTION_NAME = "security_journal_state_guard"
_ENTRY_INSERT_FUNCTION_NAME = "security_journal_entry_insert_guard"
_ENTRY_UPDATE_FUNCTION_NAME = "security_journal_entry_update_guard"
_ENTRY_INSERT_TRIGGER_NAME = "trg_security_journal_entry_insert_guard"
_ENTRY_UPDATE_TRIGGER_NAME = "trg_security_journal_entry_update_guard"

_STATE_GUARD_FUNCTION = f"""
CREATE OR REPLACE FUNCTION public.{_STATE_FUNCTION_NAME}() RETURNS trigger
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
    IF NEW.journal_generation <> OLD.journal_generation + 1 THEN
        RAISE EXCEPTION '{MESSAGE_GENERATION_NOT_PLUS_ONE}'
            USING ERRCODE = '{SQLSTATE_GENERATION_NOT_PLUS_ONE}';
    END IF;
    RETURN NEW;
END;
$body$
"""

# Cuerpo de la 0057, para el downgrade.
_PREVIOUS_STATE_GUARD_FUNCTION = f"""
CREATE OR REPLACE FUNCTION public.{_STATE_FUNCTION_NAME}() RETURNS trigger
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

# El contador ya subido en esta misma transaccion es visible aqui, de modo que `stage` (subir, insertar) y la
# reproduccion de la restauracion (subir, insertar, marcar) cumplen la comprobacion.
_ENTRY_INSERT_GUARD_FUNCTION = f"""
CREATE FUNCTION public.{_ENTRY_INSERT_FUNCTION_NAME}() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF NEW.journaled_at IS NOT NULL
       OR NEW.generation IS DISTINCT FROM (SELECT s.journal_generation FROM public.security_journal_state AS s) THEN
        RAISE EXCEPTION '{MESSAGE_ENTRY_NOT_NEXT_PENDING}'
            USING ERRCODE = '{SQLSTATE_ENTRY_NOT_NEXT_PENDING}';
    END IF;
    RETURN NEW;
END;
$body$
"""

_ENTRY_UPDATE_GUARD_FUNCTION = f"""
CREATE FUNCTION public.{_ENTRY_UPDATE_FUNCTION_NAME}() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF OLD.journaled_at IS NOT NULL OR NEW.journaled_at IS NULL THEN
        RAISE EXCEPTION '{MESSAGE_JOURNALED_AT_TRANSITION}'
            USING ERRCODE = '{SQLSTATE_JOURNALED_AT_TRANSITION}';
    END IF;
    -- Se compara la fila entera menos `journaled_at` y no una lista de columnas: enumerarlas dejaria exenta, en
    -- silencio, cualquier columna que anada una migracion futura.
    IF to_jsonb(NEW) - 'journaled_at' IS DISTINCT FROM to_jsonb(OLD) - 'journaled_at' THEN
        RAISE EXCEPTION '{MESSAGE_ENTRY_OTHER_COLUMN_CHANGED}'
            USING ERRCODE = '{SQLSTATE_ENTRY_OTHER_COLUMN_CHANGED}';
    END IF;
    RETURN NEW;
END;
$body$
"""

_REVOKE_EXECUTE_INSERT = f"REVOKE ALL ON FUNCTION public.{_ENTRY_INSERT_FUNCTION_NAME}() FROM PUBLIC"
_REVOKE_EXECUTE_UPDATE = f"REVOKE ALL ON FUNCTION public.{_ENTRY_UPDATE_FUNCTION_NAME}() FROM PUBLIC"

_CREATE_INSERT_TRIGGER = (
    f"CREATE TRIGGER {_ENTRY_INSERT_TRIGGER_NAME} "
    "BEFORE INSERT ON public.security_journal_entry "
    f"FOR EACH ROW EXECUTE FUNCTION public.{_ENTRY_INSERT_FUNCTION_NAME}()"
)
_CREATE_UPDATE_TRIGGER = (
    f"CREATE TRIGGER {_ENTRY_UPDATE_TRIGGER_NAME} "
    "BEFORE UPDATE ON public.security_journal_entry "
    f"FOR EACH ROW EXECUTE FUNCTION public.{_ENTRY_UPDATE_FUNCTION_NAME}()"
)


def upgrade() -> None:
    op.execute(_STATE_GUARD_FUNCTION)
    op.execute(_ENTRY_INSERT_GUARD_FUNCTION)
    op.execute(_REVOKE_EXECUTE_INSERT)
    op.execute(_CREATE_INSERT_TRIGGER)
    op.execute(_ENTRY_UPDATE_GUARD_FUNCTION)
    op.execute(_REVOKE_EXECUTE_UPDATE)
    op.execute(_CREATE_UPDATE_TRIGGER)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER {_ENTRY_UPDATE_TRIGGER_NAME} ON public.security_journal_entry")
    op.execute(f"DROP FUNCTION public.{_ENTRY_UPDATE_FUNCTION_NAME}()")
    op.execute(f"DROP TRIGGER {_ENTRY_INSERT_TRIGGER_NAME} ON public.security_journal_entry")
    op.execute(f"DROP FUNCTION public.{_ENTRY_INSERT_FUNCTION_NAME}()")
    op.execute(_PREVIOUS_STATE_GUARD_FUNCTION)
