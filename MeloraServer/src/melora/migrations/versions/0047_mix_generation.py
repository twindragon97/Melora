"""Mixes, recomendaciones de Inicio y sus cachés compartidas (M23b S1).

Revision ID: 0047_mix_generation
Revises: 0046_lastfm_signals
Create Date: 2026-11-02

`docs/specifications/m23b-generation.md` §6. Sólo esquema, más un cambio de datos.

- Por usuario (privadas, `ON DELETE CASCADE` desde `app_user`): `mix`, `mix_generation_state`,
  `recommendation_set`, `recommendation_item`. `mix_item` cuelga de `mix` y referencia
  `track`, así que no es dato de Last.fm.
- Compartidas, sin `user_id`: `lastfm_artist_top_track`, `lastfm_tag_cache`,
  `lastfm_tag_top_track`, `lastfm_track_duration`, `mix_candidate_resolution`,
  `ytm_background_budget`; y tres columnas nuevas en `lastfm_artist_cache`.
- Datos: `personalization_readiness.reason_code = 'generation_not_available'` pasa a
  `'initial_generation_pending'` y el `CHECK` deja de admitir el primero.

Permisos. La API sólo lee y borra lo suyo (el borrado lo exige la desvinculación); el worker
escribe todo. Ningún permiso nuevo sobre el catálogo: lo que necesite la materialización del
worker lo concede S9 cuando exista, porque `test_catalog_schema.py` fija que el worker no lee
`track_artist`.

Downgrade: devuelve el `CHECK` y el dato, quita las columnas nuevas y suelta las tablas.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0047_mix_generation"
down_revision: Union[str, None] = "0046_lastfm_signals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_MIX_KINDS = ("daily", "discovery", "deep_cuts")
_MIX_DEMANDS = ("none", "initial", "filling", "regeneration")
_MIX_OUTCOMES = (
    "published",
    "no_candidates",
    "budget_exhausted",
    "provider_down",
    "awaiting_duration",
    "attempt_limit",
)
_RECOMMENDATION_SURFACES = ("quick_picks", "because_you_played")
_ARTIST_CACHE_STATUSES = ("ok", "empty", "unknown")
_TRACK_DURATION_SOURCES = ("track_get_info", "tag_top_tracks")
_CANDIDATE_OUTCOMES = ("resolved", "no_match", "rejected")
_PERSONALIZATION_REASONS = (
    "not_linked",
    "insufficient_signals",
    "warming",
    "initial_generation_pending",
    "ready",
)
_PREVIOUS_PERSONALIZATION_REASONS = (
    "not_linked",
    "insufficient_signals",
    "warming",
    "generation_not_available",
    "initial_generation_pending",
    "ready",
)

_READINESS_REASON_CHECK = "ck_personalization_readiness_reason_code"
_USER_TABLES = ("mix", "recommendation_set")
_API_READ_TABLES = ("mix_item", "recommendation_item")
# Orden de creación; el de borrado es el inverso.
_NEW_TABLES = (
    "mix",
    "mix_item",
    "mix_generation_state",
    "recommendation_set",
    "recommendation_item",
    "lastfm_artist_top_track",
    "lastfm_tag_cache",
    "lastfm_tag_top_track",
    "lastfm_track_duration",
    "mix_candidate_resolution",
    "ytm_background_budget",
)
# Tabla de una sola fila (id = 1, sembrada aquí): el worker la lee y la actualiza, nunca la borra.
_WORKER_BUDGET_TABLE = "ytm_background_budget"
_WORKER_FULL_TABLES = tuple(t for t in _NEW_TABLES if t != _WORKER_BUDGET_TABLE)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)
    uuid_type = postgresql.UUID(as_uuid=True)
    now = sa.text("now()")

    def user_fk() -> sa.ForeignKey:
        # Una instancia nueva por columna: SQLAlchemy no deja reutilizar un `ForeignKey`.
        return sa.ForeignKey("app_user.id", ondelete="CASCADE")

    op.create_table(
        "mix",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("user_id", uuid_type, user_fk(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("slot", sa.SmallInteger(), nullable=False),
        sa.Column("current_generation", sa.Integer(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_filling", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "kind", "slot", name="uq_mix_user_kind_slot"),
        sa.CheckConstraint(_in_list("kind", _MIX_KINDS), name="ck_mix_kind"),
        sa.CheckConstraint(
            "(kind = 'daily' AND slot BETWEEN 1 AND 6) OR (kind <> 'daily' AND slot = 0)",
            name="ck_mix_slot_matches_kind",
        ),
        sa.CheckConstraint("current_generation >= 0", name="ck_mix_current_generation"),
    )

    op.create_table(
        "mix_item",
        sa.Column(
            "mix_id", uuid_type, sa.ForeignKey("mix.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "track_id", uuid_type, sa.ForeignKey("track.id", ondelete="CASCADE"), nullable=False
        ),
        sa.PrimaryKeyConstraint("mix_id", "generation", "position", name="pk_mix_item"),
        sa.CheckConstraint("position >= 0", name="ck_mix_item_position"),
    )
    op.create_index("ix_mix_item_mix_generation", "mix_item", ["mix_id", "generation"])
    op.create_index("ix_mix_item_track", "mix_item", ["track_id"])

    op.create_table(
        "mix_generation_state",
        sa.Column("user_id", uuid_type, user_fk(), primary_key=True),
        sa.Column("demand", sa.Text(), nullable=False, server_default="none"),
        sa.Column("needs_tag_fill", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cycle_turns", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_turn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.Text(), nullable=True),
        sa.CheckConstraint(
            _in_list("demand", _MIX_DEMANDS), name="ck_mix_generation_state_demand"
        ),
        sa.CheckConstraint(
            "last_outcome IS NULL OR " + _in_list("last_outcome", _MIX_OUTCOMES),
            name="ck_mix_generation_state_last_outcome",
        ),
        sa.CheckConstraint("cycle_turns >= 0", name="ck_mix_generation_state_cycle_turns"),
    )

    op.create_table(
        "recommendation_set",
        sa.Column("user_id", uuid_type, user_fk(), nullable=False),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("seed_artist_key", sa.Text(), nullable=True),
        sa.Column("seed_artist_name", sa.Text(), nullable=True),
        sa.Column("seed_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "surface", name="pk_recommendation_set"),
        sa.CheckConstraint(
            _in_list("surface", _RECOMMENDATION_SURFACES), name="ck_recommendation_set_surface"
        ),
        sa.CheckConstraint(
            "(surface = 'because_you_played' AND seed_artist_key IS NOT NULL "
            "AND seed_artist_name IS NOT NULL AND seed_changed_at IS NOT NULL) OR "
            "(surface = 'quick_picks' AND seed_artist_key IS NULL "
            "AND seed_artist_name IS NULL AND seed_changed_at IS NULL)",
            name="ck_recommendation_set_seed_matches_surface",
        ),
    )

    op.create_table(
        "recommendation_item",
        sa.Column("user_id", uuid_type, nullable=False),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "track_id", uuid_type, sa.ForeignKey("track.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column(
            "album_id", uuid_type, sa.ForeignKey("album.id", ondelete="CASCADE"), nullable=True
        ),
        sa.PrimaryKeyConstraint("user_id", "surface", "position", name="pk_recommendation_item"),
        sa.ForeignKeyConstraint(
            ["user_id", "surface"],
            ["recommendation_set.user_id", "recommendation_set.surface"],
            ondelete="CASCADE",
            name="fk_recommendation_item_set",
        ),
        sa.CheckConstraint("position >= 0", name="ck_recommendation_item_position"),
        sa.CheckConstraint(
            "(surface = 'quick_picks' AND track_id IS NOT NULL AND album_id IS NULL) OR "
            "(surface = 'because_you_played' AND album_id IS NOT NULL AND track_id IS NULL)",
            name="ck_recommendation_item_target_matches_surface",
        ),
    )

    op.add_column("lastfm_artist_cache", sa.Column("top_tracks_status", sa.Text(), nullable=True))
    op.add_column(
        "lastfm_artist_cache",
        sa.Column("top_tracks_next_due_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_lastfm_artist_cache_top_tracks_status",
        "lastfm_artist_cache",
        "top_tracks_status IS NULL OR " + _in_list("top_tracks_status", _ARTIST_CACHE_STATUSES),
    )

    op.create_table(
        "lastfm_artist_top_track",
        sa.Column(
            "artist_key",
            sa.Text(),
            sa.ForeignKey("lastfm_artist_cache.artist_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("artist_key", "title_key", name="pk_lastfm_artist_top_track"),
        sa.CheckConstraint("rank > 0", name="ck_lastfm_artist_top_track_rank"),
    )

    op.create_table(
        "lastfm_tag_cache",
        sa.Column("tag_key", sa.Text(), primary_key=True),
        sa.Column("tag_name", sa.Text(), nullable=False),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.CheckConstraint(
            "status IS NULL OR " + _in_list("status", _ARTIST_CACHE_STATUSES),
            name="ck_lastfm_tag_cache_status",
        ),
    )
    op.create_table(
        "lastfm_tag_top_track",
        sa.Column(
            "tag_key",
            sa.Text(),
            sa.ForeignKey("lastfm_tag_cache.tag_key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("artist_key", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("artist_name", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(
            "tag_key", "artist_key", "title_key", name="pk_lastfm_tag_top_track"
        ),
        sa.CheckConstraint("rank > 0", name="ck_lastfm_tag_top_track_rank"),
    )

    # Sin FK a `lastfm_artist_top_track`: la fila sirve también a conocidas y etiquetas, y
    # sobrevive al refresco de las listas. NULL en `duration_s` es «Last.fm no la tiene»;
    # «sin consultar» es no tener fila.
    op.create_table(
        "lastfm_track_duration",
        sa.Column("artist_key", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("artist_key", "title_key", name="pk_lastfm_track_duration"),
        sa.CheckConstraint(
            "duration_s IS NULL OR duration_s > 0", name="ck_lastfm_track_duration_duration_s"
        ),
        sa.CheckConstraint(
            _in_list("source", _TRACK_DURATION_SOURCES), name="ck_lastfm_track_duration_source"
        ),
    )

    op.create_table(
        "mix_candidate_resolution",
        sa.Column("artist_key", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column(
            "track_id", uuid_type, sa.ForeignKey("track.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("artist_key", "title_key", name="pk_mix_candidate_resolution"),
        sa.CheckConstraint(
            _in_list("outcome", _CANDIDATE_OUTCOMES), name="ck_mix_candidate_resolution_outcome"
        ),
        sa.CheckConstraint(
            "(outcome = 'resolved') = (track_id IS NOT NULL)",
            name="ck_mix_candidate_resolution_track_matches_outcome",
        ),
    )
    op.create_index("ix_mix_candidate_resolution_track", "mix_candidate_resolution", ["track_id"])

    op.create_table(
        "ytm_background_budget",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column("refilled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("breaker_open_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rate_limited_streak", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("id = 1", name="ck_ytm_background_budget_single_row"),
        sa.CheckConstraint(
            "rate_limited_streak >= 0", name="ck_ytm_background_budget_streak"
        ),
    )
    # La reserva es un `UPDATE ... WHERE id = 1`: sin la fila, ninguna reserva entraría nunca. Empieza
    # llena con la capacidad por defecto (20); la reserva recorta a la capacidad configurada.
    op.execute(
        "INSERT INTO ytm_background_budget (id, tokens, refilled_at, rate_limited_streak) "
        "VALUES (1, 20, now(), 0)"
    )

    # Datos: el valor que 0046 publicaba cuando el motor decía `ready` pasa a su nombre
    # definitivo, y el CHECK deja de admitir el antiguo.
    op.drop_constraint(_READINESS_REASON_CHECK, "personalization_readiness", type_="check")
    op.execute(
        "UPDATE personalization_readiness SET reason_code = 'initial_generation_pending' "
        "WHERE reason_code = 'generation_not_available'"
    )
    op.create_check_constraint(
        _READINESS_REASON_CHECK,
        "personalization_readiness",
        _in_list("reason_code", _PERSONALIZATION_REASONS),
    )

    op.execute(
        f'GRANT SELECT, DELETE ON {", ".join(_USER_TABLES)} TO "{app_role}"'
    )
    # La API sólo borra `mix_generation_state` (por `user_id`, al borrar lo generado); no la lee.
    op.execute(f'GRANT SELECT (user_id), DELETE ON mix_generation_state TO "{app_role}"')
    op.execute(f'GRANT SELECT ON {", ".join(_API_READ_TABLES)} TO "{app_role}"')
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        + ", ".join(_WORKER_FULL_TABLES)
        + f' TO "{worker_role}"'
    )
    op.execute(f'GRANT SELECT, UPDATE ON {_WORKER_BUDGET_TABLE} TO "{worker_role}"')
    # ADR-0036 punto 15: el generador corre en el worker y materializa pistas desde allí, con
    # actor de sistema. Gana escritura sobre tablas COMPARTIDAS del catálogo y sobre lo personal
    # GENERADO por él (mix, recommendation_set y sus ítems, estado de generación), nunca sobre las
    # preferencias del usuario (ADR-0004 §7.1). Mínimo privilegio: sin SELECT sobre `track_artist` ni columnas
    # nuevas de `artist` (el SELECT de `artist (id, name_normalized)` de 0046 cubre sus RETURNING).
    op.execute(f'GRANT INSERT ON artist, track, track_artist, musicbrainz_lookup TO "{worker_role}"')
    # Sólo `INSERT ... ON CONFLICT (video_id) DO NOTHING RETURNING id`; el SELECT viene de la 0016.
    op.execute(f'GRANT INSERT ON track_recording TO "{worker_role}"')
    op.execute(f'GRANT UPDATE (artwork_id) ON track TO "{worker_role}"')
    # `ArtworkStore.upsert_sources`: INSERT, y sólo lee `artwork.id` (RETURNING) y
    # `artwork_source (artwork_id, provider, source_url_canonical)` (RETURNING y SELECT de existentes).
    op.execute(f'GRANT INSERT ON artwork, artwork_source TO "{worker_role}"')
    op.execute(f'GRANT SELECT (id) ON artwork TO "{worker_role}"')
    op.execute(
        f'GRANT SELECT (artwork_id, provider, source_url_canonical) ON artwork_source TO "{worker_role}"'
    )
    # ADR-0036 punto 15, «Because you played» (M23b S13b): elegir los álbumes del catálogo de un artista y sus
    # similares. Es catálogo compartido, no datos privados. SELECT por columnas y sólo las que lee la consulta:
    # ni título ni fechas, y `album_track` sigue cerrada.
    op.execute(f'GRANT SELECT (id, primary_artist_id, release_type) ON album TO "{worker_role}"')


def downgrade() -> None:
    worker_role = validate_role_name(load_settings().db_worker.user)
    op.execute(f'REVOKE SELECT (id, primary_artist_id, release_type) ON album FROM "{worker_role}"')
    op.execute(
        f'REVOKE SELECT (artwork_id, provider, source_url_canonical) ON artwork_source FROM "{worker_role}"'
    )
    op.execute(f'REVOKE SELECT (id) ON artwork FROM "{worker_role}"')
    op.execute(f'REVOKE INSERT ON artwork, artwork_source FROM "{worker_role}"')
    op.execute(f'REVOKE UPDATE (artwork_id) ON track FROM "{worker_role}"')
    op.execute(f'REVOKE INSERT ON track_recording FROM "{worker_role}"')
    op.execute(
        f'REVOKE INSERT ON artist, track, track_artist, musicbrainz_lookup FROM "{worker_role}"'
    )
    op.drop_constraint(_READINESS_REASON_CHECK, "personalization_readiness", type_="check")
    # 0046 nunca produjo `initial_generation_pending`: todas esas filas son de la 0047.
    op.execute(
        "UPDATE personalization_readiness SET reason_code = 'generation_not_available' "
        "WHERE reason_code = 'initial_generation_pending'"
    )
    op.create_check_constraint(
        _READINESS_REASON_CHECK,
        "personalization_readiness",
        _in_list("reason_code", _PREVIOUS_PERSONALIZATION_REASONS),
    )

    op.drop_constraint(
        "ck_lastfm_artist_cache_top_tracks_status", "lastfm_artist_cache", type_="check"
    )
    for table in reversed(_NEW_TABLES):
        op.drop_table(table)
    op.drop_column("lastfm_artist_cache", "top_tracks_next_due_at")
    op.drop_column("lastfm_artist_cache", "top_tracks_status")
