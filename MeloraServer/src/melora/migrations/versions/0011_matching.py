"""El expediente de una resolución y el mapeo confirmado identidad ↔ grabación.

Revision ID: 0011_matching
Revises: 0010_keyring_check
Create Date: 2026-10-03

ADR-0001 §8 y D-84. **Dos cosas distintas que no se mezclan**, y ésa es la
decisión que da forma a estas tablas:

- `match_resolution` + `match_candidate` son el **expediente**: qué se buscó, qué
  se encontró, con qué puntuación, qué se descartó y por qué. **Nada de lo que
  hay ahí es todavía identidad.** Un candidato es una hipótesis.
- `track_recording` es el **mapeo confirmado**: esta pista canónica *es* esta
  grabación. Se escribe cuando la hipótesis se acepta, automáticamente o a mano.

Downtify no tiene ninguna de las dos: no persiste ningún mapeo Spotify ↔ videoId
y deduplica por nombre de fichero renderizado (ADR-0001 §23). Por eso allí no
existe corregir una asociación equivocada: no hay nada que corregir.

### Por qué los descartados se guardan

`match_candidate.discard_reason` no es telemetría. §13.3.3 pide que «Needs your
pick» enseñe los descartados con su motivo, y §5.2 pide expresamente que un
candidato bloqueado por palabra negativa **siga siendo elegible a mano**. Si los
descartados no estuvieran en la tabla, la pantalla de M12 no podría ofrecerlos y
el usuario perdería la última palabra sobre su propia música.

### Privilegios

La aplicación escribe expedientes y mapeos: es quien resuelve. No tiene `DELETE`
sobre `track_recording`.

**Y eso compra menos de lo que esta sección decía.** La auditoría de seguridad de
M11 (M11-5) lo comprobó ejecutando: `melora_app` conserva `UPDATE`, y un `UPDATE`
sin `WHERE` sobre `track_recording.video_id` reapunta la pool **global** de todas
las pistas -- exactamente el daño que quitar el `DELETE` pretendía evitar, y sin
dejar rastro. El `UPDATE` es necesario para el `ON CONFLICT DO UPDATE` de
`record_confirmed_match`, y aquí no hay granularidad útil que conceder, porque la
columna peligrosa es justo la que hay que actualizar.

Dicho sin adornos: **hoy el `GRANT` no es el control.** Quitar el `DELETE` evita
el borrado silencioso y nada más. El control de verdad tiene que ser un registro
append-only de los cambios de `video_id` -- un disparador que escriba en
`audit_event`, o canalizar la escritura por una función `SECURITY DEFINER` que
registre --, y eso pertenece a M24a, que es donde nace la corrección
administrativa. Queda escrito aquí en vez de dejar una garantía que el esquema no
da: M5b costó nueve hallazgos de ese patrón exacto.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0011_matching"
down_revision: Union[str, None] = "0010_keyring_check"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Los cinco finales del contrato (§14), más los estados de una tarea pendiente
#: (ADR-0001 §84). Se fijan como CHECK y no como ENUM de PostgreSQL: un ENUM
#: obliga a una migración para añadir un valor, y estos van a crecer con M12.
_STATES = (
    "resolved_auto",
    "needs_choice",
    "no_candidates",
    "transient_failure",
    "insufficient_metadata",
    "resolved_manual",
    "dismissed",
    "expired",
)

_REQUEST_KINDS = ("user_play", "import", "loved_sync", "admin")
_BANDS = ("high", "medium", "low")
_STAGES = ("search", "album_rescue")
_CONFIDENCE = ("asserted", "matched_auto", "matched_manual")

_DISCARD_REASONS = (
    "no_video_id",
    "negative_keyword",
    "title_mismatch",
    "artist_mismatch",
    "duration_out_of_range",
    "unavailable",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    op.create_table(
        "match_resolution",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        # El objetivo, tal y como se buscó. Se guarda aunque sea redundante con
        # el catálogo: una decisión solo es reproducible (invariante 4) si se
        # sabe **con qué datos** se tomó, y los del catálogo pueden cambiar.
        sa.Column("target_title", sa.Text(), nullable=False),
        sa.Column("target_artists", postgresql.JSONB(), nullable=False),
        sa.Column("target_album", sa.Text(), nullable=True),
        sa.Column("target_duration_s", sa.Integer(), nullable=True),
        sa.Column("target_explicit", sa.Boolean(), nullable=True),
        #: De dónde vino. Texto opaco: `spotify:track:…`, un id de Last.fm, lo
        #: que sea. El resolvedor no lo interpreta (invariante 6).
        sa.Column("source_reference", sa.Text(), nullable=True),
        sa.Column("request_kind", sa.Text(), nullable=False),
        # D-34: cada usuario ve sus propias solicitudes. `NULL` para las que no
        # tienen dueño (una importación de sistema, una reconciliación).
        sa.Column(
            "requested_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("resolved_by_stage", sa.Text(), nullable=True),
        #: Solo en `transient_failure`: el **tipo** del fallo, nunca su mensaje.
        #: Un mensaje de proveedor arrastra la consulta, y la consulta lleva lo
        #: que el usuario está buscando.
        sa.Column("failure_kind", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(_in_list("state", _STATES), name="ck_match_resolution_state"),
        sa.CheckConstraint(
            _in_list("request_kind", _REQUEST_KINDS), name="ck_match_resolution_kind"
        ),
        sa.CheckConstraint(
            f"resolved_by_stage IS NULL OR {_in_list('resolved_by_stage', _STAGES)}",
            name="ck_match_resolution_stage",
        ),
        # Un fallo transitorio no tiene etapa que lo resolviera, y un resultado
        # resuelto no tiene fallo. Dejarlo al código permitiría filas que se
        # contradicen a sí mismas.
        sa.CheckConstraint(
            "(failure_kind IS NULL) OR (state = 'transient_failure')",
            name="ck_match_resolution_failure_only_when_transient",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(target_artists) = 'array'",
            name="ck_match_resolution_artists_is_array",
        ),
    )
    op.create_index(
        "ix_match_resolution_state", "match_resolution", ["state", "created_at"]
    )
    op.create_index(
        "ix_match_resolution_requester", "match_resolution", ["requested_by_user_id"]
    )

    op.create_table(
        "match_candidate",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "resolution_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("match_resolution.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("artists", postgresql.JSONB(), nullable=False),
        sa.Column("album_title", sa.Text(), nullable=True),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("explicit", sa.Boolean(), nullable=True),
        sa.Column("video_type", sa.Text(), nullable=True),
        # El desglose completo, no solo el total: invariante 4. Con el total
        # solo se puede ordenar; con las partes se puede decir **qué señal**
        # falló, que es lo que permite arreglar el algoritmo y no solo la fila.
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("breakdown", postgresql.JSONB(), nullable=True),
        sa.Column("band", sa.Text(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("degradations", postgresql.JSONB(), nullable=True),
        # Los descartados viven aquí, con su motivo: §13.3.3 y §5.2.
        sa.Column("discard_reason", sa.Text(), nullable=True),
        sa.Column("discard_detail", sa.Text(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            f"band IS NULL OR {_in_list('band', _BANDS)}", name="ck_match_candidate_band"
        ),
        sa.CheckConstraint(_in_list("stage", _STAGES), name="ck_match_candidate_stage"),
        sa.CheckConstraint(
            f"discard_reason IS NULL OR {_in_list('discard_reason', _DISCARD_REASONS)}",
            name="ck_match_candidate_discard_reason",
        ),
        # O está puntuado, o está descartado. Nunca las dos cosas, nunca
        # ninguna: una fila con score **y** motivo de descarte no significa
        # nada, y una sin ninguno de los dos tampoco.
        sa.CheckConstraint(
            "(discard_reason IS NULL) <> (score IS NULL)",
            name="ck_match_candidate_scored_xor_discarded",
        ),
        sa.CheckConstraint(
            "score IS NULL OR (score BETWEEN 0 AND 100)",
            name="ck_match_candidate_score_range",
        ),
        sa.UniqueConstraint(
            "resolution_id", "video_id", name="ux_match_candidate_once_per_resolution"
        ),
    )
    op.create_index("ix_match_candidate_resolution", "match_candidate", ["resolution_id"])

    op.create_table(
        "track_recording",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column(
            "resolution_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("match_resolution.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_verified_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            _in_list("confidence", _CONFIDENCE), name="ck_track_recording_confidence"
        ),
        # Una pista canónica tiene **una** grabación asociada. Si hace falta
        # cambiarla, es una corrección administrativa explícita (M24a), no una
        # segunda fila que conviva con la primera y deje la identidad ambigua.
        sa.UniqueConstraint("track_id", name="ux_track_recording_one_per_track"),
    )
    op.create_index("ix_track_recording_video", "track_recording", ["video_id"])

    app_role = validate_role_name(load_settings().db_app.user)
    for table in ("match_resolution", "match_candidate"):
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO "{app_role}"')
    # Sin `DELETE`: ver el docstring. Un mapeo confirmado es una afirmación
    # sobre la pool global, y deshacerlo es una operación administrativa.
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON track_recording TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("track_recording")
    op.drop_table("match_candidate")
    op.drop_table("match_resolution")
