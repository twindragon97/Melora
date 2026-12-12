"""Nombres neutrales para las siete tablas del grafo de artistas.

Revision ID: 0090_graph_table_names
Revises: 0089_graph_provider

### Que hace

Desde la 0089 las tablas guardan datos de mas de un proveedor, asi que el prefijo `lastfm_` ya no describe su
contenido. Se renombran las tablas y todas sus claves, restricciones CHECK e indices, de modo que ninguna conserve
`lastfm_` en el nombre:

| antes                     | despues                 |
|---------------------------|-------------------------|
| `lastfm_artist_cache`     | `graph_artist`          |
| `lastfm_similar_artist`   | `graph_similar_artist`  |
| `lastfm_artist_tag`       | `graph_artist_tag`      |
| `lastfm_artist_top_track` | `graph_artist_top_track`|
| `lastfm_tag_cache`        | `graph_tag`             |
| `lastfm_tag_top_track`    | `graph_tag_track`       |
| `lastfm_track_duration`   | `graph_track_duration`  |

`lastfm_cache_usage` y `mix_candidate_resolution` no cambian.

### Permisos

Los `GRANT` viajan con la tabla (van por OID). Aun asi se reemite el `GRANT SELECT` por columnas de
`graph_track_duration` al rol de la API, igual que la 0089, para que la cabeza no dependa de que nadie lo haya
tocado entre medias.

### Idempotencia y downgrade

La autorreparacion de la restauracion puede reaplicar la cabeza: la tabla se renombra con `IF EXISTS` y cada
restriccion solo si todavia tiene el nombre anterior. El `downgrade` renombra de vuelta con las mismas guardas.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0090_graph_table_names"
down_revision: Union[str, None] = "0089_graph_provider"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DURATION_API_COLUMNS = "provider, artist_key, title_key, normalizer_version, duration_s, expires_at"

# (tabla anterior, tabla nueva, ((restriccion anterior, restriccion nueva), ...))
# Una clave primaria renombrada arrastra su indice, que lleva el mismo nombre.
_RENAMES = (
    (
        "lastfm_artist_cache",
        "graph_artist",
        (
            ("lastfm_artist_cache_pkey", "graph_artist_pkey"),
            ("ck_lastfm_artist_cache_provider", "ck_graph_artist_provider"),
            ("ck_lastfm_artist_cache_similar_status", "ck_graph_artist_similar_status"),
            ("ck_lastfm_artist_cache_tags_status", "ck_graph_artist_tags_status"),
            ("ck_lastfm_artist_cache_top_tracks_status", "ck_graph_artist_top_tracks_status"),
        ),
    ),
    (
        "lastfm_similar_artist",
        "graph_similar_artist",
        (
            ("pk_lastfm_similar_artist", "pk_graph_similar_artist"),
            ("fk_lastfm_similar_artist_lastfm_artist_cache", "fk_graph_similar_artist_graph_artist"),
            ("ck_lastfm_similar_artist_provider", "ck_graph_similar_artist_provider"),
            ("ck_lastfm_similar_artist_match", "ck_graph_similar_artist_match"),
        ),
    ),
    (
        "lastfm_artist_tag",
        "graph_artist_tag",
        (
            ("pk_lastfm_artist_tag", "pk_graph_artist_tag"),
            ("fk_lastfm_artist_tag_lastfm_artist_cache", "fk_graph_artist_tag_graph_artist"),
            ("ck_lastfm_artist_tag_provider", "ck_graph_artist_tag_provider"),
            ("ck_lastfm_artist_tag_weight", "ck_graph_artist_tag_weight"),
        ),
    ),
    (
        "lastfm_artist_top_track",
        "graph_artist_top_track",
        (
            ("pk_lastfm_artist_top_track", "pk_graph_artist_top_track"),
            ("fk_lastfm_artist_top_track_lastfm_artist_cache", "fk_graph_artist_top_track_graph_artist"),
            ("ck_lastfm_artist_top_track_provider", "ck_graph_artist_top_track_provider"),
            ("ck_lastfm_artist_top_track_rank", "ck_graph_artist_top_track_rank"),
        ),
    ),
    (
        "lastfm_tag_cache",
        "graph_tag",
        (
            ("lastfm_tag_cache_pkey", "graph_tag_pkey"),
            ("ck_lastfm_tag_cache_provider", "ck_graph_tag_provider"),
            ("ck_lastfm_tag_cache_status", "ck_graph_tag_status"),
        ),
    ),
    (
        "lastfm_tag_top_track",
        "graph_tag_track",
        (
            ("pk_lastfm_tag_top_track", "pk_graph_tag_track"),
            ("fk_lastfm_tag_top_track_lastfm_tag_cache", "fk_graph_tag_track_graph_tag"),
            ("ck_lastfm_tag_top_track_provider", "ck_graph_tag_track_provider"),
            ("ck_lastfm_tag_top_track_rank", "ck_graph_tag_track_rank"),
        ),
    ),
    (
        "lastfm_track_duration",
        "graph_track_duration",
        (
            ("pk_lastfm_track_duration", "pk_graph_track_duration"),
            ("ck_lastfm_track_duration_provider", "ck_graph_track_duration_provider"),
            ("ck_lastfm_track_duration_duration_s", "ck_graph_track_duration_duration_s"),
            ("ck_lastfm_track_duration_source", "ck_graph_track_duration_source"),
        ),
    ),
)


def _rename_constraint(table: str, old_name: str, new_name: str) -> None:
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_constraint "
        f"WHERE conname = '{old_name}' AND conrelid = to_regclass('{table}')) THEN "
        f"ALTER TABLE {table} RENAME CONSTRAINT {old_name} TO {new_name}; END IF; END $$"
    )


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    for old_table, new_table, constraints in _RENAMES:
        op.execute(f"ALTER TABLE IF EXISTS {old_table} RENAME TO {new_table}")
        for old_name, new_name in constraints:
            _rename_constraint(new_table, old_name, new_name)

    op.execute(f'GRANT SELECT ({_DURATION_API_COLUMNS}) ON graph_track_duration TO "{app_role}"')


def downgrade() -> None:
    for old_table, new_table, constraints in _RENAMES:
        op.execute(f"ALTER TABLE IF EXISTS {new_table} RENAME TO {old_table}")
        for old_name, new_name in constraints:
            _rename_constraint(old_table, new_name, old_name)
