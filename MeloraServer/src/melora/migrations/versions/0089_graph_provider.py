"""Columna `provider` y claves compuestas en las siete tablas del grafo de artistas.

Revision ID: 0089_graph_provider
Revises: 0088_lastfm_pro_required

### Que hace

Las siete tablas del grafo (`lastfm_artist_cache`, `lastfm_similar_artist`, `lastfm_artist_tag`,
`lastfm_artist_top_track`, `lastfm_tag_cache`, `lastfm_tag_top_track`, `lastfm_track_duration`) pasan a poder guardar
datos de mas de un proveedor:

- `provider text NOT NULL DEFAULT 'lastfm'` con un CHECK sobre `_GRAPH_PROVIDERS`. El valor por defecto migra los datos
  existentes: todo lo guardado hasta hoy es de Last.fm.
- `provider` pasa al principio de cada clave primaria. Las claves foraneas de las hijas hacia `lastfm_artist_cache` y
  `lastfm_tag_cache` pasan a ser compuestas `(provider, clave)` con `ON DELETE CASCADE` y nombre explicito.
- Columnas nuevas, todas `text NULL`: `external_id` en `lastfm_artist_cache`, `lastfm_artist_top_track` y
  `lastfm_tag_top_track`; `similar_external_id` en `lastfm_similar_artist`.
- El CHECK de `lastfm_track_duration.source` admite tres origenes mas (`_TRACK_DURATION_SOURCES`).

Los nombres de las claves primarias no cambian; las claves foraneas reciben el nombre `fk_<tabla>_<padre>`.

### Permisos

`melora_app` tiene `GRANT SELECT` por columnas sobre `lastfm_track_duration` (0049). Se le anade `provider` para que
la API pueda filtrar por proveedor. El resto de roles tiene permisos de tabla entera y cubre las columnas nuevas.

### Idempotencia y downgrade

`ADD COLUMN IF NOT EXISTS` y `DROP CONSTRAINT IF EXISTS` antes de cada `ADD`, porque la autorreparacion de la
restauracion puede reaplicar la cabeza. El `downgrade` aborta si hay filas de otro proveedor o con un origen de
duracion nuevo, porque devolver el esquema anterior las haria colisionar o violaria el CHECK; si no, restituye el
esquema de la 0088.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0089_graph_provider"
down_revision: Union[str, None] = "0088_lastfm_pro_required"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_GRAPH_PROVIDERS = ("lastfm", "listenbrainz")
_TRACK_DURATION_SOURCES_BEFORE = ("track_get_info", "tag_top_tracks")
_TRACK_DURATION_SOURCES = (
    "track_get_info",
    "tag_top_tracks",
    "top_recordings",
    "recording_metadata",
    "musicbrainz_recording",
)
_DURATION_API_COLUMNS_BEFORE = "artist_key, title_key, normalizer_version, duration_s, expires_at"
_DURATION_API_COLUMNS = "provider, " + _DURATION_API_COLUMNS_BEFORE

# (tabla, clave primaria, columna de la clave sin `provider`)
_PARENTS = (
    ("lastfm_artist_cache", "lastfm_artist_cache_pkey", "artist_key"),
    ("lastfm_tag_cache", "lastfm_tag_cache_pkey", "tag_key"),
)
# (tabla, clave primaria, columnas de la clave sin `provider`, tabla padre, columna hacia el padre, FK anterior)
_CHILDREN = (
    (
        "lastfm_similar_artist",
        "pk_lastfm_similar_artist",
        "artist_key, similar_key",
        "lastfm_artist_cache",
        "artist_key",
        "lastfm_similar_artist_artist_key_fkey",
    ),
    (
        "lastfm_artist_tag",
        "pk_lastfm_artist_tag",
        "artist_key, tag_key",
        "lastfm_artist_cache",
        "artist_key",
        "lastfm_artist_tag_artist_key_fkey",
    ),
    (
        "lastfm_artist_top_track",
        "pk_lastfm_artist_top_track",
        "artist_key, title_key",
        "lastfm_artist_cache",
        "artist_key",
        "lastfm_artist_top_track_artist_key_fkey",
    ),
    (
        "lastfm_tag_top_track",
        "pk_lastfm_tag_top_track",
        "tag_key, artist_key, title_key",
        "lastfm_tag_cache",
        "tag_key",
        "lastfm_tag_top_track_tag_key_fkey",
    ),
)
_DURATION = ("lastfm_track_duration", "pk_lastfm_track_duration", "artist_key, title_key")
_NEW_COLUMNS = (
    ("lastfm_artist_cache", "external_id"),
    ("lastfm_artist_top_track", "external_id"),
    ("lastfm_tag_top_track", "external_id"),
    ("lastfm_similar_artist", "similar_external_id"),
)
_SOURCE_CHECK = "ck_lastfm_track_duration_source"


def _in_list(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _fk_name(table: str, parent: str) -> str:
    return f"fk_{table}_{parent}"


def _provider_check_name(table: str) -> str:
    return f"ck_{table}_provider"


def _tables() -> tuple[str, ...]:
    return tuple(table for table, *_ in (*_PARENTS, *_CHILDREN, _DURATION))


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    for table in _tables():
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS provider text NOT NULL DEFAULT 'lastfm'")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_provider_check_name(table)}")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {_provider_check_name(table)} "
            f"CHECK (provider IN ({_in_list(_GRAPH_PROVIDERS)}))"
        )
    for table, column in _NEW_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} text NULL")

    # Las claves foraneas dependen de la clave primaria del padre: caen antes y se recrean despues.
    for table, _pk, _columns, parent, _parent_column, old_fk in _CHILDREN:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {old_fk}")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_fk_name(table, parent)}")

    for table, pk, column in _PARENTS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY (provider, {column})")
    for table, pk, columns, *_ in _CHILDREN:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY (provider, {columns})")
    table, pk, columns = _DURATION
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY (provider, {columns})")

    for table, _pk, _columns, parent, parent_column, _old_fk in _CHILDREN:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {_fk_name(table, parent)} "
            f"FOREIGN KEY (provider, {parent_column}) REFERENCES {parent} (provider, {parent_column}) "
            "ON DELETE CASCADE"
        )

    op.execute(f"ALTER TABLE lastfm_track_duration DROP CONSTRAINT IF EXISTS {_SOURCE_CHECK}")
    op.execute(
        f"ALTER TABLE lastfm_track_duration ADD CONSTRAINT {_SOURCE_CHECK} "
        f"CHECK (source IN ({_in_list(_TRACK_DURATION_SOURCES)}))"
    )

    op.execute(f'GRANT SELECT ({_DURATION_API_COLUMNS}) ON lastfm_track_duration TO "{app_role}"')


def downgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    for table in _tables():
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {table} WHERE provider <> 'lastfm') THEN "
            f"RAISE EXCEPTION 'downgrade 0089 abortado: {table} tiene filas de otro proveedor'; "
            "END IF; END $$"
        )
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM lastfm_track_duration "
        f"WHERE source NOT IN ({_in_list(_TRACK_DURATION_SOURCES_BEFORE)})) THEN "
        "RAISE EXCEPTION 'downgrade 0089 abortado: lastfm_track_duration tiene un origen de duracion nuevo'; "
        "END IF; END $$"
    )

    op.execute(f'REVOKE SELECT (provider) ON lastfm_track_duration FROM "{app_role}"')

    op.execute(f"ALTER TABLE lastfm_track_duration DROP CONSTRAINT IF EXISTS {_SOURCE_CHECK}")
    op.execute(
        f"ALTER TABLE lastfm_track_duration ADD CONSTRAINT {_SOURCE_CHECK} "
        f"CHECK (source IN ({_in_list(_TRACK_DURATION_SOURCES_BEFORE)}))"
    )

    for table, _pk, _columns, parent, _parent_column, _old_fk in _CHILDREN:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_fk_name(table, parent)}")

    table, pk, columns = _DURATION
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY ({columns})")
    for table, pk, columns, *_ in _CHILDREN:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY ({columns})")
    for table, pk, column in _PARENTS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk} PRIMARY KEY ({column})")

    for table, _pk, _columns, parent, parent_column, old_fk in _CHILDREN:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {old_fk} "
            f"FOREIGN KEY ({parent_column}) REFERENCES {parent} ({parent_column}) ON DELETE CASCADE"
        )

    for table, column in _NEW_COLUMNS:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
    for table in _tables():
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_provider_check_name(table)}")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS provider")
