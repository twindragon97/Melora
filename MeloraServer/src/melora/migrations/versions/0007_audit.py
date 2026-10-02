"""Esquema de auditoría: `audit_event`, `user_tombstone` y los disparadores
que hacen la auditoría *append-only*.

Revision ID: 0007_audit
Revises: 0006_catalog
Create Date: 2026-09-30

`docs/specifications/m5b-security-foundations.md` paso 2; ADR-0006 §13.1,
§13.2, §13.5 y §13.6; ADR-0004 §7.1. Solo el esquema y su defensa en base de
datos: el escritor de auditoría, `pseudonymize_audit` y la purga por
retención son encargos aparte.

**Fuera de alcance, a propósito** (D-104): el diario de seguridad
(`tombstone_journal_entry`, `deletion_generation`) y `app_user.credential_state`
no se crean aquí. Ninguno tiene escritor en M5b; una tabla sin escritor es un
esquema que nadie ha probado contra un uso real.

### `audit_event`: los campos de ADR-0006 §13.1, tal cual

Hecho, Actor, Objetivo usuario y Detalle, más `retention_days_at_insert`
(§13.5). Decisiones que la tabla del ADR deja abiertas y que se fijan aquí:

- `resource_type` y `resource_id` son **anulables**: una acción que tiene por
  objetivo a un usuario lo dice con `target_user_id` y no tiene recurso (la
  regla 3 de §13.1 prohíbe esconder un identificador de usuario en un campo
  que la seudonimización no conoce). `resource_id` es `text`, no `uuid`,
  porque el recurso puede ser un identificador de instancia, de ajuste o de
  job, y solo puede existir con `resource_type`.
- `actor_session_id` **no** es clave foránea. Una FK a `session` obligaría a
  elegir entre `CASCADE` (borraría auditoría), `RESTRICT` (impediría revocar
  o purgar sesiones) o `SET NULL` (un `UPDATE` sobre auditoría que el
  disparador correctamente rechazaría). Es una instantánea, como
  `actor_display_name`.
- `reason` está acotado a 500 caracteres (§13.1 regla 4 exige acotarlo sin
  fijar el número). `reason_redacted = true` exige `reason IS NULL`: una fila
  no puede afirmar que su texto fue redactado y conservarlo.
- `retention_days_at_insert >= 180`: el mínimo duro de D-103 también vale para
  el valor copiado. Sin él, un escritor defectuoso (o una inyección SQL)
  insertaría una entrada con `retention_days_at_insert = 1` y la haría
  caducable de inmediato, saltándose la protección de §13.5.

**`ON DELETE RESTRICT` sobre `actor_user_id` y `target_user_id`.** Si la
seudonimización no se ha ejecutado, eliminar al usuario tiene que **fallar**.
Las alternativas son peores: `SET NULL` sería un `UPDATE` de identidad a
`null` sin seudónimo (la fila perdería a su actor y nadie sabría de quién era
el rastro), y `CASCADE` borraría la auditoría al eliminar la cuenta, que es
exactamente lo que D-85 prohíbe. `RESTRICT` convierte el olvido de
`pseudonymize_audit` en un error ruidoso en el borrado, no en una pérdida
silenciosa.

**`CHECK` de exclusión identidad/seudónimo** (§13.1 regla 5): `actor_user_id`
y `actor_pseudonym` no pueden ser ambos no nulos; ídem el objetivo. Es una
restricción de fila y no una convención porque la seudonimización es una
transición, no una copia: una fila con identidad y seudónimo a la vez
enlazaría ambos y anularía la garantía de §13.2 de que el vínculo solo se
recorre en un sentido.

### `user_tombstone`: los cinco campos de §13.2, ninguno más

`id`, `subject_digest`, `digest_key_version`, `pseudonym`, `deleted_at`. Sin
`user_id` en claro, nombre, email ni rol. **El vínculo es unidireccional**: el
`subject_digest` es un HMAC con clave (`k_tombstone`), así que dado un
`user_id` (que solo existe ya en un backup anterior) y la clave se encuentra
el seudónimo, pero dado el seudónimo no hay camino de vuelta al `user_id`: el
seudónimo es aleatorio, no derivado. Las dos restricciones `UNIQUE` compran
cosas distintas: `subject_digest` único hace que un usuario eliminado tenga
**un solo** seudónimo aunque se elimine dos veces (`INSERT … ON CONFLICT DO
NOTHING` de §13.3, seudónimo estable tras restaurar); `pseudonym` único hace
que dos usuarios distintos jamás compartan seudónimo, que fusionaría sus
rastros en la lectura de auditoría. El formato del seudónimo
(`deleted-user:` + 128 bits en base32 Crockford = 26 caracteres) se comprueba
con un `CHECK`: un seudónimo con forma libre invitaría a derivarlo de datos
del usuario.

### Los disparadores (ADR-0006 §13.6): el centro de esta migración

`audit_event_guard_update` deja pasar un `UPDATE` **solo si** es la transición
de §13.3 y nada más:

1. Todo lo que no es identidad ni `reason` es idéntico (se compara `to_jsonb`
   de `OLD` y `NEW` sin esas claves: una columna añadida en el futuro queda
   **inmutable por defecto**, falla cerrada, en vez de mutable hasta que
   alguien se acuerde de tocar el disparador).
2. Si cambia el bloque del actor, tiene que ser `actor_user_id` no nulo →
   `null`, con `actor_display_name` y `actor_session_id` a `null` y un
   `actor_pseudonym` no nulo que **exista en `user_tombstone`**.
3. Ídem para el bloque del objetivo, y además `reason` → `null` con
   `reason_redacted = true`. `reason` solo puede cambiar junto con esa
   transición.

La **inversa** (poner un `user_id` en una fila ya seudonimizada) es un cambio
del bloque del actor cuyo `OLD.actor_user_id` ya es `null`: no es la
transición, se rechaza. Lo mismo cambiar un seudónimo por otro.

La exigencia de que el seudónimo exista en `user_tombstone` **estrecha** la
letra de §13.6, que solo habla de "identidad → `null` + seudónimo". Sin ella,
una aplicación comprometida podría anular la atribución de las acciones de un
Admin activo escribiendo un seudónimo inventado: la transición serviría para
borrar rastro, no para proteger a un usuario eliminado. §13.3 obtiene el
tombstone **antes** de seudonimizar, así que el uso legítimo la cumple.

`audit_event_guard_delete` rechaza el `DELETE` de una entrada no caducada.
Caduca cuando `now() > occurred_at + max(retention_days_at_insert,
audit.retention_days)` (§13.5). El `max` es lo que impide que acortar el
ajuste acorte la vida de entradas ya escritas: un administrador no puede usar
`audit.retention_days` para borrar su propio rastro reciente. Los días se
cuentan como bloques de 24 horas exactas, no como `interval '1 day'`, que en
PostgreSQL depende de la zona horaria de la sesión (23 o 25 horas al cruzar un
cambio de hora) y haría que la misma fila caducara a horas distintas según
quién ejecute el `DELETE`.

**Cómo lee el disparador `audit.retention_days`.** De una tabla de una sola
fila, `audit_retention_setting`, que crea esta migración, a través de la
función `audit_retention_days()`. Alternativas descartadas:

- *Parámetro de sesión (`SET`/`current_setting`)*: lo fija quien llama, así que
  el valor no sería "el ajuste de instancia" sino lo que cada conexión diga; y
  no persiste entre reinicios.
- *Constante en el disparador*: el ajuste no se podría cambiar sin una
  migración, y ADR-0006 §13.5 lo declara ajuste de instancia.
- *Tabla genérica de ajustes de instancia*: todavía no existe; crear una
  ahora, con su modelo de tipos y su registro, sería diseñar el milestone de
  ajustes dentro de una migración de auditoría. Cuando exista, esta fila pasa
  a ser una clave suya y `audit_retention_days()` se reescribe en una
  migración.

La tabla lleva el **mínimo duro de 180 días** (D-103) como `CHECK`: la base de
datos rechaza un valor menor sea cual sea el código que escriba. Valor inicial
730 (D-103). La función es `SECURITY DEFINER` (propiedad de `melora_owner`)
para que el `melora_worker`, que ejecuta la purga y no puede leer el ajuste
como tabla (ADR-0004 §7.1 no le da nada sobre ella), pueda evaluar el
disparador sin ampliarle privilegios. Fija su `search_path` para que un
esquema o un objeto temporal no pueda suplantar `public.audit_retention_setting`.

### Permisos (ADR-0004 §7.1)

- `melora_owner` es propietario de tablas, funciones y disparadores (la
  migración corre como él) y es el único que puede desactivarlos. Ninguna
  concesión a `melora_app` ni `melora_worker` incluye `TRUNCATE`, `TRIGGER`,
  `REFERENCES` ni `ALTER`, y ninguno es superusuario, así que tampoco pueden
  fijar `session_replication_role`. `TRUNCATE` no dispara disparadores de
  fila: por eso la garantía sobre `audit_event` frente a `melora_app` es la
  **ausencia** de ese privilegio, no un disparador.
- `melora_app` sobre `audit_event`: `SELECT`, `INSERT`, `DELETE` y `UPDATE`
  **solo de las nueve columnas** que §13.3 puede tocar. Es más estrecho que el
  "DML" de la tabla de §7.1 y es coherente con ella: el disparador limita los
  `UPDATE` y `DELETE` de todos modos, y el privilegio de columna hace que un
  `UPDATE` de `action` o `occurred_at` ni siquiera llegue al disparador.
- `melora_worker` sobre `audit_event`: `INSERT` y `DELETE` (el que el
  disparador admita, la purga de §13.5). **Sin `UPDATE` y, deliberadamente,
  sin `SELECT`**: §7.1 no lo concede. Consecuencia que debe resolver el
  encargo de la purga: un `DELETE … WHERE` necesita leer las columnas que
  filtra, y un `INSERT … RETURNING` también.
- `melora_app` sobre `user_tombstone`: `SELECT` e `INSERT`. Ningún consumidor
  actualiza ni borra un tombstone (§13.5: su vida no depende de la auditoría),
  así que `UPDATE` y `DELETE` serían privilegio sin consumidor. El worker no
  toca la tabla (ADR-0010 §2.3).
- `melora_app` sobre `audit_retention_setting`: `SELECT` y `UPDATE` de
  `retention_days` (el ajuste lo cambia `server.settings.manage`, §13.5).
  `melora_worker`, nada: lee el valor solo a través de la función.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0007_audit"
down_revision: Union[str, None] = "0006_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# D-103: valor inicial y mínimo duro de `audit.retention_days`.
_DEFAULT_RETENTION_DAYS = 730
_MINIMUM_RETENTION_DAYS = 180

# §13.1 regla 4: `reason` acotado. El número lo fija esta migración.
_REASON_MAX_LENGTH = 500

_ROLES_AT_TIME = "('owner', 'admin', 'listener')"

# Columnas de `audit_event` que §13.3 puede modificar. Son también las únicas
# sobre las que `melora_app` recibe `UPDATE`. La lista de claves dentro de
# `_GUARD_UPDATE_FUNCTION` debe coincidir con esta.
_PSEUDONYMISABLE_COLUMNS: tuple[str, ...] = (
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

_GUARD_UPDATE_FUNCTION = """
CREATE FUNCTION audit_event_guard_update() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    -- Todo lo que 13.3 puede tocar. El resto de to_jsonb(OLD) debe ser
    -- identico; una columna nueva queda inmutable hasta que se decida lo
    -- contrario.
    mutable_keys constant text[] := ARRAY[
        'actor_user_id', 'actor_display_name', 'actor_session_id',
        'actor_pseudonym', 'target_user_id', 'target_display_name',
        'target_pseudonym', 'reason', 'reason_redacted'
    ];
    actor_changed boolean;
    target_changed boolean;
BEGIN
    IF (to_jsonb(OLD) - mutable_keys) IS DISTINCT FROM (to_jsonb(NEW) - mutable_keys) THEN
        RAISE EXCEPTION 'audit_event es append-only: solo se pueden modificar los campos de identidad y reason (ADR-0006 13.3)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    actor_changed :=
        (OLD.actor_user_id, OLD.actor_display_name, OLD.actor_session_id, OLD.actor_pseudonym)
        IS DISTINCT FROM
        (NEW.actor_user_id, NEW.actor_display_name, NEW.actor_session_id, NEW.actor_pseudonym);
    target_changed :=
        (OLD.target_user_id, OLD.target_display_name, OLD.target_pseudonym)
        IS DISTINCT FROM
        (NEW.target_user_id, NEW.target_display_name, NEW.target_pseudonym);

    IF actor_changed THEN
        IF OLD.actor_user_id IS NULL
           OR NEW.actor_user_id IS NOT NULL
           OR NEW.actor_display_name IS NOT NULL
           OR NEW.actor_session_id IS NOT NULL
           OR NEW.actor_pseudonym IS NULL
           OR NOT EXISTS (
               SELECT 1 FROM public.user_tombstone WHERE pseudonym = NEW.actor_pseudonym
           )
        THEN
            RAISE EXCEPTION 'audit_event es append-only: el bloque del actor solo admite identidad -> null + seudonimo de un tombstone (ADR-0006 13.3)'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    END IF;

    IF target_changed THEN
        IF OLD.target_user_id IS NULL
           OR NEW.target_user_id IS NOT NULL
           OR NEW.target_display_name IS NOT NULL
           OR NEW.target_pseudonym IS NULL
           OR NOT EXISTS (
               SELECT 1 FROM public.user_tombstone WHERE pseudonym = NEW.target_pseudonym
           )
           OR NEW.reason IS NOT NULL
           OR NEW.reason_redacted IS NOT TRUE
        THEN
            RAISE EXCEPTION 'audit_event es append-only: el bloque del objetivo solo admite identidad -> null + seudonimo de un tombstone, con reason -> null y reason_redacted (ADR-0006 13.3)'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
    ELSIF (OLD.reason, OLD.reason_redacted) IS DISTINCT FROM (NEW.reason, NEW.reason_redacted) THEN
        -- reason solo cambia junto con la seudonimizacion del objetivo.
        RAISE EXCEPTION 'audit_event es append-only: reason solo cambia al seudonimizar el objetivo (ADR-0006 13.3)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    RETURN NEW;
END;
$body$
"""

_RETENTION_FUNCTION = """
CREATE FUNCTION audit_retention_days() RETURNS integer
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
    SELECT retention_days FROM public.audit_retention_setting
$body$
"""

_GUARD_DELETE_FUNCTION = """
CREATE FUNCTION audit_event_guard_delete() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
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


def upgrade() -> None:
    op.create_table(
        "user_tombstone",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("subject_digest", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("digest_key_version", sa.Integer(), nullable=False),
        sa.Column("pseudonym", sa.Text(), nullable=False, unique=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        # HMAC-SHA256: 32 bytes exactos. Un digest de otra longitud no es un
        # subject_digest y no podría casar con ninguno recalculado.
        sa.CheckConstraint(
            "octet_length(subject_digest) = 32", name="ck_user_tombstone_subject_digest_length"
        ),
        sa.CheckConstraint("digest_key_version >= 1", name="ck_user_tombstone_digest_key_version"),
        # 128 bits en base32 Crockford = 26 caracteres (sin I, L, O, U).
        sa.CheckConstraint(
            "pseudonym ~ '^deleted-user:[0-9A-HJKMNP-TV-Z]{26}$'",
            name="ck_user_tombstone_pseudonym_format",
        ),
    )

    op.create_table(
        "audit_retention_setting",
        # Una sola fila: la clave es una constante verdadera.
        sa.Column("singleton", sa.Boolean(), primary_key=True, server_default=sa.true()),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.CheckConstraint("singleton", name="ck_audit_retention_setting_singleton"),
        sa.CheckConstraint(
            f"retention_days >= {_MINIMUM_RETENTION_DAYS}",
            name="ck_audit_retention_setting_minimum",
        ),
    )
    op.execute(
        "INSERT INTO audit_retention_setting (singleton, retention_days) "
        f"VALUES (true, {_DEFAULT_RETENTION_DAYS})"
    )

    op.create_table(
        "audit_event",
        # Hecho
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("resource_type", sa.Text(), nullable=True),
        sa.Column("resource_id", sa.Text(), nullable=True),
        # Actor
        sa.Column("actor_kind", sa.Text(), nullable=False),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("actor_display_name", sa.Text(), nullable=True),
        sa.Column("actor_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_role_at_time", sa.Text(), nullable=True),
        sa.Column("actor_pseudonym", sa.Text(), nullable=True),
        # Objetivo usuario
        sa.Column(
            "target_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("target_display_name", sa.Text(), nullable=True),
        sa.Column("target_role_at_time", sa.Text(), nullable=True),
        sa.Column("target_pseudonym", sa.Text(), nullable=True),
        # Detalle
        sa.Column("change_summary", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reason_redacted", sa.Boolean(), nullable=False, server_default=sa.false()),
        # Retención (§13.5)
        sa.Column("retention_days_at_insert", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('succeeded', 'denied', 'failed')", name="ck_audit_event_outcome"
        ),
        sa.CheckConstraint("actor_kind IN ('user', 'system')", name="ck_audit_event_actor_kind"),
        sa.CheckConstraint(
            f"actor_role_at_time IS NULL OR actor_role_at_time IN {_ROLES_AT_TIME}",
            name="ck_audit_event_actor_role",
        ),
        sa.CheckConstraint(
            f"target_role_at_time IS NULL OR target_role_at_time IN {_ROLES_AT_TIME}",
            name="ck_audit_event_target_role",
        ),
        # §13.1 regla 5.
        sa.CheckConstraint(
            "NOT (actor_user_id IS NOT NULL AND actor_pseudonym IS NOT NULL)",
            name="ck_audit_event_actor_identity_exclusive",
        ),
        sa.CheckConstraint(
            "NOT (target_user_id IS NOT NULL AND target_pseudonym IS NOT NULL)",
            name="ck_audit_event_target_identity_exclusive",
        ),
        sa.CheckConstraint(
            "resource_id IS NULL OR resource_type IS NOT NULL",
            name="ck_audit_event_resource_id_needs_type",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(change_summary) = 'object'", name="ck_audit_event_change_summary_object"
        ),
        sa.CheckConstraint(
            f"reason IS NULL OR char_length(reason) <= {_REASON_MAX_LENGTH}",
            name="ck_audit_event_reason_length",
        ),
        sa.CheckConstraint(
            "NOT reason_redacted OR reason IS NULL", name="ck_audit_event_redacted_has_no_reason"
        ),
        sa.CheckConstraint(
            f"retention_days_at_insert >= {_MINIMUM_RETENTION_DAYS}",
            name="ck_audit_event_retention_minimum",
        ),
    )
    # Orden de lectura de la API de auditoría y criterio de la purga.
    op.create_index("ix_audit_event_occurred_at_id", "audit_event", ["occurred_at", "id"])
    # Dos consultas los necesitan: la comprobación de `ON DELETE RESTRICT` al
    # borrar un usuario y la búsqueda de sus filas en `pseudonymize_audit`.
    # Parciales porque tras seudonimizar la columna es `null` en casi todas.
    op.create_index(
        "ix_audit_event_actor_user_id",
        "audit_event",
        ["actor_user_id"],
        postgresql_where=sa.text("actor_user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_audit_event_target_user_id",
        "audit_event",
        ["target_user_id"],
        postgresql_where=sa.text("target_user_id IS NOT NULL"),
    )

    op.execute(_RETENTION_FUNCTION)
    op.execute(_GUARD_UPDATE_FUNCTION)
    op.execute(_GUARD_DELETE_FUNCTION)
    op.execute(
        "CREATE TRIGGER audit_event_guard_update BEFORE UPDATE ON audit_event "
        "FOR EACH ROW EXECUTE FUNCTION audit_event_guard_update()"
    )
    op.execute(
        "CREATE TRIGGER audit_event_guard_delete BEFORE DELETE ON audit_event "
        "FOR EACH ROW EXECUTE FUNCTION audit_event_guard_delete()"
    )

    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    # Las funciones nacen ejecutables por PUBLIC. Los disparadores no necesitan
    # `EXECUTE` para dispararse; `audit_retention_days()` sí, porque el
    # disparador de borrado la llama con los privilegios de quien borra.
    for trigger_function in ("audit_event_guard_update()", "audit_event_guard_delete()"):
        op.execute(f"REVOKE ALL ON FUNCTION {trigger_function} FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION audit_retention_days() FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION audit_retention_days() TO "{app_role}", "{worker_role}"')

    updatable_columns = ", ".join(_PSEUDONYMISABLE_COLUMNS)
    op.execute(f'GRANT SELECT, INSERT, DELETE ON audit_event TO "{app_role}"')
    op.execute(f'GRANT UPDATE ({updatable_columns}) ON audit_event TO "{app_role}"')
    op.execute(f'GRANT INSERT, DELETE ON audit_event TO "{worker_role}"')
    op.execute(f'GRANT SELECT, INSERT ON user_tombstone TO "{app_role}"')
    op.execute(f'GRANT SELECT ON audit_retention_setting TO "{app_role}"')
    op.execute(f'GRANT UPDATE (retention_days) ON audit_retention_setting TO "{app_role}"')

    # Tercer disparador: quien escribe **no elige** cuándo ocurrió ni cuánto
    # dura.
    #
    # El hueco que cierra lo encontró la propia implementación: `occurred_at` y
    # `retention_days_at_insert` llegaban en el `INSERT`, así que un escritor
    # comprometido podía antedatar una entrada con la retención mínima y
    # borrarla después **legítimamente** -- el disparador de borrado la vería
    # caducada y la dejaría pasar. Solo podría hacerlo con entradas que él mismo
    # escribió, y ése es justo el rastro que importa cuando el atacante es la
    # aplicación.
    #
    # Ahora los dos valores los pone el servidor y se ignora lo que mande el
    # llamador. No se rechaza el `INSERT` con valores distintos: rechazarlo
    # obligaría a cada escritor a conocer el ajuste vigente para poder escribir,
    # y un escritor que falla es una acción sin auditar.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.audit_event_stamp_on_insert()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            -- El propietario del esquema queda fuera: ADR-0006 13.6 pone
            -- explicitamente al operador y al superusuario fuera del modelo de
            -- amenaza, y melora_owner ya puede desactivar este disparador. La
            -- guarda existe para constrenir a la **aplicacion**, que es quien
            -- podria estar comprometida; eximir al propietario no afloja nada y
            -- deja trabajar a la preparacion de pruebas y al mantenimiento.
            IF pg_catalog.pg_get_userbyid(
                   (SELECT relowner FROM pg_class
                     WHERE oid = 'audit_event'::regclass)
               ) = current_user THEN
                RETURN NEW;
            END IF;
            NEW.occurred_at := now();
            NEW.retention_days_at_insert := public.audit_retention_days();
            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_event_stamp_on_insert
        BEFORE INSERT ON audit_event
        FOR EACH ROW
        EXECUTE FUNCTION public.audit_event_stamp_on_insert();
        """
    )


def downgrade() -> None:
    op.drop_table("audit_event")
    op.execute("DROP FUNCTION audit_event_stamp_on_insert()")
    op.execute("DROP FUNCTION audit_event_guard_delete()")
    op.execute("DROP FUNCTION audit_event_guard_update()")
    op.execute("DROP FUNCTION audit_retention_days()")
    op.drop_table("audit_retention_setting")
    op.drop_table("user_tombstone")
