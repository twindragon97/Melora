"""La cola de adquisición: un job por pista, N solicitantes, y que sobreviva.

Revision ID: 0016_acquisition
Revises: 0015_chosen_candidate
Create Date: 2026-10-10

ADR-0005 §1. Subconjunto de M13 (D-115): entra lo que una descarga de **una**
pista necesita, y no entran las columnas de lote (`eff_local_rank`,
`eff_bulk_created_at`, `eff_bulk_id`) porque su derivación está en §16.6 y hasta
M14 no hay de qué derivarlas. Tres columnas sin consumidor es justo lo que
`.claude/rules/code-style.md` prohíbe.

### Las dos invariantes que son índices y no código

**Un job activo por `(track_id, variant_key)`.** Es la garantía de D-09 y D-34 --
dos usuarios piden la misma canción y no se descarga dos veces -- y se expresa
como único **parcial** sobre los estados no terminales. Que sea estructural y no
una comprobación en Python es el punto: ADR-0005 §15 exige que se sostenga bajo
contención real, con varios workers, y una comprobación de código no puede
hacerlo sin un lock.

El parcial deja fuera los terminales a propósito: un job `failed` de ayer no
puede impedir pedir la pista hoy.

**Un solicitante vivo por `(job_id, user_id)`.** Pedir dos veces no duplica la
atribución. También cubre pedir la misma pista desde dos listas distintas, que
es lo que D-82 añadirá en M14.

### Lo que esta migración **no** concede

`melora_app` no recibe `DELETE` sobre `job_event`: es append-only, por el mismo
motivo que `audit_event` en M5b -- la evidencia de lo que pasó no la borra quien
lo provocó -- y porque la retención de ADR-0005 §14 es una operación con su
propio rol, no un borrado desde la ruta HTTP.

`melora_worker` sólo toca lo que ejecuta: reclama jobs, escribe progreso,
registra intentos y publica assets. **No** toca `job_requester`, porque la
atribución es dato privado de usuario (ADR-0003 frontera 7: el worker no conoce
datos privados) y el worker no necesita saber quién espera para descargar.

### `resulting_asset_id` sin clave ajena

Apunta a `audio_asset.id`, pero sin `FOREIGN KEY`. Motivo: la reconciliación de
ADR-0004 §3 marca `missing` un asset cuyo fichero desapareció y **no borra la
fila**, así que la clave ajena nunca se violaría en la práctica; a cambio, una
purga futura de jobs terminales (§14) tendría que decidir qué hacer con la
referencia. Se prefiere la comprobación explícita al acoplamiento, igual que
`0015` hizo con `chosen_video_id`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0016_acquisition"
down_revision: Union[str, None] = "0015_chosen_candidate"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: `JobState`. AT-11 compara esta tupla con el enum del dominio.
_JOB_STATES = (
    "requested",
    "resolving",
    "awaiting_pick",
    "queued",
    "paused",
    "downloading",
    "validating",
    "available",
    "failed",
    "cancelled",
)

#: Los tres terminales, que el único parcial deja fuera.
_TERMINAL_JOB_STATES = ("available", "failed", "cancelled")

#: `JobPhase`.
_JOB_PHASES = ("probing", "fetching", "postprocessing", "ingesting")

#: `RequesterOrigin`.
_REQUESTER_ORIGINS = (
    "play_confirm",
    "explicit_download",
    "download_all",
    "playlist_import",
    "admin",
)

#: `RequesterState`.
_REQUESTER_STATES = ("active", "paused", "cancelled", "fulfilled")

#: `FailureClass`.
_FAILURE_CLASSES = (
    "transient",
    "unavailable",
    "rate_limited",
    "upstream_changed",
    "not_found",
    "forbidden",
    "validation",
    "poison",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def _not_in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} NOT IN ({rendered})"


def upgrade() -> None:
    op.create_table(
        "acquisition_job",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # La clave de convergencia es `(track_id, variant_key)` y no el título,
        # ni el `videoId`, ni el hash del fichero (ADR-0001 §8): dos usuarios
        # que llegan desde caminos distintos a la misma grabación convergen, y
        # la versión explicit y la clean **no** convergen nunca.
        sa.Column("variant_key", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("phase", sa.Text(), nullable=True),
        # Nullable: la prioridad administrativa es excepcional (ADR-0005 §4) y
        # «sin prioridad» no es lo mismo que «prioridad cero».
        sa.Column("admin_priority", sa.Integer(), nullable=True),
        sa.Column(
            "attempts", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        # Cuántas veces este job se ha recuperado por expiración de lease sin
        # dejar un error. Pasado el tope, `failure_class = poison`.
        sa.Column(
            "lease_recoveries",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "bytes_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        # Nullable y lo será a menudo: un stream sin `Content-Length` no lo da.
        # De ahí que `percent` y `eta_s` del contrato sean `null` en ese caso en
        # vez de un número inventado (D-37, ADR-0005 §11).
        sa.Column("bytes_total", sa.BigInteger(), nullable=True),
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_class", sa.Text(), nullable=True),
        # Texto legible para la UI, **sin secretos**: ni cookies, ni PO tokens,
        # ni URLs firmadas (ADR-0005 §11, último punto).
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        # Para la regla antiinanición de ADR-0005 §5.6, que llega en M15. Se
        # escribe desde M13 porque es el instante en que el job se volvió
        # elegible y no se puede reconstruir después.
        sa.Column(
            "first_eligible_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
        # Sin `FOREIGN KEY` a propósito: ver el docstring.
        sa.Column("resulting_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            _in_list("state", _JOB_STATES), name="ck_acquisition_job_state"
        ),
        sa.CheckConstraint(
            f"phase IS NULL OR {_in_list('phase', _JOB_PHASES)}",
            name="ck_acquisition_job_phase",
        ),
        sa.CheckConstraint(
            f"failure_class IS NULL OR {_in_list('failure_class', _FAILURE_CLASSES)}",
            name="ck_acquisition_job_failure_class",
        ),
        # Un asset resultante sólo tiene sentido en el terminal correcto. Sin
        # esto, un job `failed` podría quedar apuntando a un asset y la pool
        # tendría dos versiones de la verdad.
        sa.CheckConstraint(
            "resulting_asset_id IS NULL OR state = 'available'",
            name="ck_acquisition_job_asset_only_when_available",
        ),
        # Y al revés: `available` sin asset sería anunciar disponibilidad sin
        # bytes, que es exactamente lo que la publicación atómica evita.
        sa.CheckConstraint(
            "state <> 'available' OR resulting_asset_id IS NOT NULL",
            name="ck_acquisition_job_available_needs_asset",
        ),
        sa.CheckConstraint(
            "bytes_total IS NULL OR bytes_total >= 0",
            name="ck_acquisition_job_bytes_total_not_negative",
        ),
        sa.CheckConstraint(
            "bytes_done >= 0", name="ck_acquisition_job_bytes_done_not_negative"
        ),
    )

    # **La invariante central de ADR-0005.** Un job activo por pista y variante.
    op.create_index(
        "ux_acquisition_job_active_per_variant",
        "acquisition_job",
        ["track_id", "variant_key"],
        unique=True,
        postgresql_where=sa.text(_not_in_list("state", _TERMINAL_JOB_STATES)),
    )
    # El índice de la reclamación: el worker busca `queued` cuyo
    # `next_attempt_at` ya pasó. `NULLS FIRST` porque un job que nunca ha
    # fallado no tiene `next_attempt_at` y es el más elegible de todos.
    op.create_index(
        "ix_acquisition_job_claimable",
        "acquisition_job",
        ["state", sa.text("next_attempt_at NULLS FIRST")],
    )
    # Para el reaper: leases vencidos.
    op.create_index(
        "ix_acquisition_job_lease",
        "acquisition_job",
        ["lease_expires_at"],
        postgresql_where=sa.text("lease_expires_at IS NOT NULL"),
    )

    op.create_table(
        "job_requester",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("acquisition_job.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            _in_list("origin", _REQUESTER_ORIGINS), name="ck_job_requester_origin"
        ),
        sa.CheckConstraint(
            _in_list("state", _REQUESTER_STATES), name="ck_job_requester_state"
        ),
    )
    op.create_index(
        "ux_job_requester_live",
        "job_requester",
        ["job_id", "user_id"],
        unique=True,
        postgresql_where=sa.text(_in_list("state", ("active", "paused"))),
    )
    # La consulta de «mis descargas».
    op.create_index(
        "ix_job_requester_user", "job_requester", ["user_id", "state"]
    )

    op.create_table(
        "job_attempt",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("acquisition_job.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        # Qué se intentó descargar. Es la referencia de la fuente, no una URL
        # firmada: esas caducan y no se guardan nunca (ADR-0005 §11).
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "bytes_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        sa.CheckConstraint(
            f"error_class IS NULL OR {_in_list('error_class', _FAILURE_CLASSES)}",
            name="ck_job_attempt_error_class",
        ),
        sa.UniqueConstraint(
            "job_id", "attempt_no", name="ux_job_attempt_no_per_job"
        ),
    )

    op.create_table(
        "job_event",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("acquisition_job.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        # Texto libre a propósito, igual que `audit_event.action`: el catálogo
        # de eventos crece con el algoritmo y no debe necesitar una migración.
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("from_state", sa.Text(), nullable=True),
        sa.Column("to_state", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
    )
    op.create_index("ix_job_event_job", "job_event", ["job_id", "occurred_at"])

    settings = load_settings()
    app_role = validate_role_name(settings.db_app.user)
    worker_role = validate_role_name(settings.db_worker.user)

    # La ruta HTTP admite solicitudes, las retira y lee estado. No descarga, así
    # que no necesita escribir progreso ni intentos.
    op.execute(
        f'GRANT SELECT, INSERT, UPDATE ON acquisition_job TO "{app_role}"'
    )
    op.execute(
        f'GRANT SELECT, INSERT, UPDATE ON job_requester TO "{app_role}"'
    )
    op.execute(f'GRANT SELECT ON job_attempt TO "{app_role}"')
    # Append-only: sin `UPDATE` ni `DELETE`, por el motivo de `audit_event`.
    op.execute(f'GRANT SELECT, INSERT ON job_event TO "{app_role}"')

    # El worker ejecuta. No toca `job_requester`: la atribución es dato privado
    # y el worker no necesita saber quién espera para descargar.
    op.execute(f'GRANT SELECT, UPDATE ON acquisition_job TO "{worker_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON job_attempt TO "{worker_role}"')
    op.execute(f'GRANT SELECT, INSERT ON job_event TO "{worker_role}"')
    # Publica el asset y lo enlaza a la pista. Sin `DELETE`: un asset que
    # desaparece se marca `missing`, no se borra (ADR-0004 §3).
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON audio_asset TO "{worker_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON track_asset TO "{worker_role}"')
    op.execute(f'GRANT SELECT ON track TO "{worker_role}"')
    op.execute(f'GRANT SELECT ON track_recording TO "{worker_role}"')


def downgrade() -> None:
    op.drop_table("job_event")
    op.drop_table("job_attempt")
    op.drop_table("job_requester")
    op.drop_table("acquisition_job")
