"""Cierra tres agujeros de las guardas de auditoría, encontrados en los gates de M5b.

Revision ID: 0009_audit_guard_hardening
Revises: 0008_audit_purge
Create Date: 2026-10-02

Los tres se **confirmaron ejecutando** contra la base real con los roles reales
(`scripts/attack_audit_triggers.py`), no leyendo. Ese script existe porque la
auditoría de M5b devolvió BLOCK señalando que nadie había atacado nunca estas
guardas: lo intentó y Windows le negó los puertos para levantar un PostgreSQL de
usar y tirar.

### 1. La aplicación podía anular la atribución de un usuario **vivo**

El disparador de `UPDATE` solo bendice la transición de §13.3, y además exige
que el seudónimo exista en `user_tombstone` -- un endurecimiento que se añadió
pensando justamente en esto. **No servía**, porque `melora_app` tenía `INSERT`
sobre `user_tombstone`: bastaba con fabricarse un tombstone con un digest de 32
bytes cualesquiera y aplicar su seudónimo a las filas de cualquier actor. La
fila sigue ahí, el recuento no cambia, y la atribución desaparece. Encima, al
mover el bloque de objetivo el disparador **obliga** a poner `reason` a `NULL`,
así que el único efecto garantizado de la operación es destruir evidencia.

La corrección no es afinar el disparador, es quitar el privilegio: **el único
camino de producción que anonimiza corre como `melora_owner`**
(`identity/user_deletion.py`), así que `melora_app` no necesita ni `UPDATE`
sobre `audit_event` ni `INSERT` sobre `user_tombstone`. Sin esos dos, el ataque
no tiene por dónde empezar.

**Lo que esto le deja pendiente a M25:** ADR-0004 §8.4 dice que la
reconciliación tras restaurar la ejecuta `melora_app`, y necesitará anonimizar.
Cuando llegue, lo correcto es una función `SECURITY DEFINER` -- el patrón que ya
usan `audit_retention_days()` y la purga de `0008` -- y no devolverle el
privilegio directo. Queda dicho aquí para que ese milestone no lo resuelva
abriendo el boquete otra vez.

### 2. Se podía borrar la marca de inicio del diario

`m5b-security-foundations.md` §11.1 exime a `audit.started` de la caducidad, y
explica por qué: si la purga se la llevara, la siguiente entrada escribiría una
`audit.started` nueva y el diario afirmaría haber empezado en una fecha falsa.
Esa exención estaba implementada **solo dentro de la función de purga**, no en
el disparador de borrado. O sea: la protección era "la purga es educada", no "la
base lo impide". Con una instancia más vieja que su retención, un `DELETE FROM
audit_event WHERE action = 'audit.started'` pasaba.

Ahora la condición está en el disparador, que es la única capa que debe
sostenerse frente a la aplicación.

### 3. El disparador de sellado dependía del `search_path` del llamador

`audit_event_stamp_on_insert()` era la única función de estas migraciones sin
`SET search_path`, y resolvía `pg_class` sin calificar para averiguar si quien
escribe es el propietario. Una función de seguridad cuya corrección depende de
la configuración de quien la llama no es una guarda. No se demostró explotable
-- haría falta poder crear una relación temporal llamada `pg_class` --, pero se
corrige igual: es gratis y era la única inconsistencia de su clase.
"""

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0009_audit_guard_hardening"
down_revision: Union[str, None] = "0008_audit_purge"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PSEUDONYMIZABLE_COLUMNS = (
    "actor_user_id",
    "actor_display_name",
    "actor_session_id",
    "actor_pseudonym",
    "target_user_id",
    "target_display_name",
    "target_pseudonym",
    "reason",
    "reason_redacted",
)

_GUARD_DELETE_HARDENED = """
CREATE OR REPLACE FUNCTION audit_event_guard_delete() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    -- La marca de inicio no caduca nunca (m5b §11.1). Si se pudiera borrar, la
    -- siguiente entrada escribiria una `audit.started` nueva y el diario diria
    -- haber empezado en una fecha falsa -- lo contrario de para lo que existe.
    -- La purga ya la excluia; faltaba aqui, que es la capa que se sostiene
    -- frente a la aplicacion.
    IF OLD.action = 'audit.started' THEN
        RAISE EXCEPTION 'audit_event es append-only: la marca de inicio del diario no se borra'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    -- ADR-0006 13.5: caduca cuando now() > occurred_at + max(retention_days_at_insert,
    -- audit.retention_days). El max impide que acortar el ajuste acorte entradas ya
    -- escritas. Dias de 24 h exactas: interval '1 day' depende de la zona horaria.
    IF now() <= OLD.occurred_at + (
        greatest(OLD.retention_days_at_insert, public.audit_retention_days())
        * 24 * interval '1 hour'
    ) THEN
        RAISE EXCEPTION 'audit_event es append-only: la entrada % no ha caducado segun la retencion (ADR-0006 13.5)', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN OLD;
END;
$body$
"""

_STAMP_HARDENED = """
CREATE OR REPLACE FUNCTION public.audit_event_stamp_on_insert() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    -- El propietario del esquema queda fuera: ADR-0006 13.6 pone al operador
    -- fuera del modelo de amenaza, y melora_owner ya puede desactivar este
    -- disparador. `pg_catalog` calificado y `search_path` fijado: antes la
    -- respuesta dependia del search_path del llamador.
    IF pg_catalog.pg_get_userbyid(
           (SELECT relowner FROM pg_catalog.pg_class
             WHERE oid = 'public.audit_event'::regclass)
       ) = current_user THEN
        RETURN NEW;
    END IF;
    NEW.occurred_at := now();
    NEW.retention_days_at_insert := public.audit_retention_days();
    RETURN NEW;
END;
$body$
"""


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    # 1. La aplicacion deja de poder tocar el rastro. Ver el docstring.
    for column in _PSEUDONYMIZABLE_COLUMNS:
        op.execute(f'REVOKE UPDATE ({column}) ON audit_event FROM "{app_role}"')
    op.execute(f'REVOKE UPDATE ON audit_event FROM "{app_role}"')
    op.execute(f'REVOKE INSERT ON user_tombstone FROM "{app_role}"')

    # 2 y 3.
    op.execute(_GUARD_DELETE_HARDENED)
    op.execute(_STAMP_HARDENED)


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    op.execute(f'GRANT INSERT ON user_tombstone TO "{app_role}"')
    for column in _PSEUDONYMIZABLE_COLUMNS:
        op.execute(f'GRANT UPDATE ({column}) ON audit_event TO "{app_role}"')

    # Las funciones vuelven a su version de 0008/0007: se recrean alli si hace
    # falta bajar mas. Bajar solo esta migracion deja las guardas endurecidas,
    # que es el lado seguro de un downgrade parcial.
