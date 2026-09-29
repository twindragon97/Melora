"""Esquema de catálogo: artista, álbum, pista, sus relaciones y medios.

Revision ID: 0006_catalog
Revises: 0005_permissions
Create Date: 2026-09-28

`docs/specifications/m6-catalog.md` §2 y §7 (pasos 1-3). Es el paso 2 del §7
de esa especificación: solo el esquema. `catalog/` (dominio puro) vive en
`src/melora/catalog/`; los tres endpoints de navegación y la semilla son
encargos aparte.

### Por qué estas ocho tablas y no menos

`artist`, `album`, `track`, `album_track`, `track_artist`, `audio_asset` y
`track_asset` son el modelo canónico de ADR-0001 §2, campo por campo.
`demo_catalog_row` es la marca explícita de M6 §5.1 guarda 3. **No hay tabla
`artwork`** (D-98): el campo `artwork` del contrato viaja a `null` en M6, y
una tabla vacía sin productor y tres columnas que nadie rellena serían peor
que la migración de tres líneas que hará falta el día que las imágenes
entren.

### `album_track`: por qué la clave primaria NO es `(album_id, track_id,
disc_no, track_no)`

Esa clave permitiría que la misma pista ocupara dos posiciones distintas en
el mismo álbum -- dos filas con el mismo `(album_id, track_id)` pero
`disc_no`/`track_no` distintos -- que no es ninguna situación real del
dominio: una edición de un álbum coloca cada grabación en **una** posición.
Lo que sí es real, y es la relación N:M deliberada que ADR-0001 §2 exige, es
que la **misma** `Track` aparezca en **dos álbumes distintos** (el original y
un recopilatorio): eso son dos filas con `album_id` distinto, que la clave
elegida permite sin problema.

La clave primaria es por tanto `(album_id, track_id)`: "esta grabación
aparece como mucho una vez en este álbum". La restricción `UNIQUE
(album_id, disc_no, track_no)` es la mitad que faltaba: "esta posición la
ocupa como mucho una grabación". Las dos juntas son las dos direcciones de
"una pista, una posición, por álbum" que el enunciado pedía distinguir.

### Enumeraciones cerradas: `CHECK`, no solo Python

`release_type`, `edition`, `explicitness`, `version_type`,
`track_artist.role`, `audio_asset.state`, `track_asset.bound_by` y
`demo_catalog_row.entity_type` son conjuntos cerrados de ADR-0001 §2 y §3.
Vivir solo en un `Enum` de Python los deja sin defensa frente a cualquier
escritor que no pase por ese código (una migración de datos a mano, una
consulta directa de mantenimiento): el `CHECK` los hace imposibles de violar
sin importar quién escriba. `edition` no tiene un catálogo cerrado explícito
en ADR-0001 (`standard/deluxe/remaster/…`); se fija aquí un conjunto inicial
razonable para la semilla de M6 (`standard`, `deluxe`, `remaster`,
`anniversary`, `expanded`); ampliarlo es una migración nueva, igual que
cualquier otro cambio de un `CHECK` de enumeración.

### `remaster_year` y `version_label` no llevan aquí ninguna lógica de
`variant_key`

Ese cálculo vive en `catalog/variant.py`, no en esta migración: la migración
fija la **forma** de los datos (`version_label` nunca `NULL`, siempre cadena
vacía cuando no hay calificador, porque alimenta `variant_key`); quien decide
**cómo** se renderiza cada campo dentro del hash es el módulo de dominio, con
sus propios vectores de prueba fijos.

### Índices: solo los que algo consulta ya en M6

- `ix_artist_name_normalized_id` sobre `(name_normalized, id)`: es el orden
  exacto de `GET /api/v1/artists` (ADR-0011 §3) y el desempate de su cursor.
- `ix_album_primary_artist_release` sobre
  `(primary_artist_id, release_date, title_normalized)`: es el orden de
  "un artista con sus álbumes" (M6 §4, `release_date` primero, `title`
  después). El `NULLS LAST` que pide la especificación es el comportamiento
  por defecto de PostgreSQL para `ORDER BY ... ASC` (los `NULL` ordenan como
  mayores que cualquier valor), así que un índice B-tree corriente ya sirve
  ese orden sin cláusula adicional.
- `ux_album_track_position` (única) sobre `(album_id, disc_no, track_no)`
  cubre además el orden de "un álbum con sus pistas" (`disc_no`, `track_no`).

No se añade ningún índice sobre `track.primary_artist_id`: ninguna de las
tres consultas de M6 filtra `track` por artista directamente (la página de
artista lista discografía, no pistas propias); añadirlo hoy sería un índice
sin consulta.

### Permisos

`melora_app` recibe `SELECT` sobre **siete** de las ocho -- todas menos
`demo_catalog_row`, que es la marca de desarrollo y no catálogo ni medios
(`_APP_READABLE_TABLES`) --, y nada más: en M6 el único
escritor de catálogo es la semilla de desarrollo, que corre como
`melora_owner` (ADR-0004 §7.1, M6 §2.4). **Nada en absoluto para
`melora_worker`**: en M6 el worker no toca catálogo -- no hay descarga
todavía (M13) -- y conceder una lectura que ningún código usa sería
privilegio sin consumidor, el mismo patrón que `0005_permissions` ya evitó
con `user_permission_grant`.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0006_catalog"
down_revision: Union[str, None] = "0005_permissions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Todas las tablas que crea esta migración, en orden de creación (padres antes
# que hijos) para que las FK se puedan declarar dentro de `create_table` sin
# forward-reference. `downgrade()` las recorre al revés.
_CREATED_TABLES: tuple[str, ...] = (
    "artist",
    "album",
    "track",
    "album_track",
    "track_artist",
    "audio_asset",
    "track_asset",
    "demo_catalog_row",
)

# Las que `melora_app` puede leer: catálogo y medios, y **nada más**
# (m6-catalog.md §2.4). `demo_catalog_row` queda fuera a propósito y es la
# única diferencia con `_CREATED_TABLES`.
#
# Estaba dentro, y era un privilegio sin consumidor -- exactamente lo que el
# docstring de esta migración presume de evitar con `melora_worker`, dos
# párrafos más abajo. No es explotable hoy porque ningún endpoint la lee, pero
# `melora_app` es el rol alcanzable desde HTTP, y la tabla es la marca de la
# que depende la guarda 2 de la semilla: dar lectura al rol que sirve
# peticiones no aporta nada y permitiría enumerar qué filas del catálogo son
# datos de demostración. Lo encontraron por separado la revisión de código y
# la auditoría de seguridad de M6.
_APP_READABLE_TABLES: tuple[str, ...] = tuple(
    table for table in _CREATED_TABLES if table != "demo_catalog_row"
)


def upgrade() -> None:
    op.create_table(
        "artist",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_normalized", sa.Text(), nullable=False),
        sa.Column("disambiguation", sa.Text(), nullable=True),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_artist_name_normalized_id", "artist", ["name_normalized", "id"])

    op.create_table(
        "album",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_normalized", sa.Text(), nullable=False),
        sa.Column(
            "primary_artist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("release_date", sa.Date(), nullable=True),
        sa.Column("release_type", sa.Text(), nullable=False),
        sa.Column("edition", sa.Text(), nullable=False),
        sa.Column("total_tracks", sa.Integer(), nullable=True),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "release_type IN ('album', 'single', 'ep', 'compilation')",
            name="ck_album_release_type",
        ),
        sa.CheckConstraint(
            "edition IN ('standard', 'deluxe', 'remaster', 'anniversary', 'expanded')",
            name="ck_album_edition",
        ),
    )
    op.create_index(
        "ix_album_primary_artist_release",
        "album",
        ["primary_artist_id", "release_date", "title_normalized"],
    )

    op.create_table(
        "track",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_normalized", sa.Text(), nullable=False),
        sa.Column(
            "primary_artist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("duration_ms_canonical", sa.Integer(), nullable=False),
        # Siempre NULL en v1 (ADR-0001 §5 R1): ninguna fuente de v1 entrega
        # ISRC. La columna existe como estructura latente para cuando exista
        # un enriquecedor que lo aporte.
        sa.Column("isrc", sa.Text(), nullable=True),
        sa.Column("version_type", sa.Text(), nullable=False),
        sa.Column("explicitness", sa.Text(), nullable=False),
        # Nunca NULL, cadena vacía cuando no hay calificador: alimenta
        # `variant_key` (`catalog/variant.py`), y un `NULL` ahí obligaría a
        # ese cálculo a decidir dos veces qué significa "sin etiqueta".
        sa.Column("version_label", sa.Text(), nullable=False),
        sa.Column("remaster_year", sa.Integer(), nullable=True),
        sa.Column("is_official_audio", sa.Boolean(), nullable=False),
        sa.Column("variant_key", sa.Text(), nullable=False),
        sa.Column("normalizer_version", sa.Integer(), nullable=False),
        sa.Column(
            "merged_into_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "version_type IN ('original', 'radio_edit', 'extended', 'remix', 'live', "
            "'acoustic', 'instrumental', 'remaster', 'demo', 'edit', 'cover', 'rerecording')",
            name="ck_track_version_type",
        ),
        sa.CheckConstraint(
            "explicitness IN ('explicit', 'clean', 'unknown')",
            name="ck_track_explicitness",
        ),
    )

    op.create_table(
        "album_track",
        sa.Column(
            "album_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("album.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("disc_no", sa.Integer(), nullable=False),
        sa.Column("track_no", sa.Integer(), nullable=False),
        sa.UniqueConstraint("album_id", "disc_no", "track_no", name="ux_album_track_position"),
    )

    op.create_table(
        "track_artist",
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "artist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("artist.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("role", sa.Text(), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "role IN ('primary', 'featured', 'remixer', 'performer')",
            name="ck_track_artist_role",
        ),
    )

    op.create_table(
        "audio_asset",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("content_sha256", sa.Text(), nullable=False, unique=True),
        sa.Column("storage_ref", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("container", sa.Text(), nullable=False),
        sa.Column("codec", sa.Text(), nullable=False),
        sa.Column("bitrate_bps", sa.Integer(), nullable=False),
        sa.Column("sample_rate_hz", sa.Integer(), nullable=False),
        sa.Column("channels", sa.Integer(), nullable=False),
        sa.Column("duration_ms_measured", sa.Integer(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        # Nullable: es atribución (D-45), no identidad del asset; un asset
        # incorporado sin una solicitud propia que lo origine (corrección
        # administrativa, importación local futura de D-16) no tiene nada
        # que poner aquí.
        sa.Column("acquired_by_source_id", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "state IN ('downloading', 'validating', 'available', 'quarantined', "
            "'missing', 'superseded')",
            name="ck_audio_asset_state",
        ),
    )

    op.create_table(
        "track_asset",
        sa.Column(
            "track_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("track.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("audio_asset.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("bound_by", sa.Text(), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("bound_by IN ('auto', 'admin')", name="ck_track_asset_bound_by"),
    )

    op.create_table(
        "demo_catalog_row",
        sa.Column("entity_type", sa.Text(), primary_key=True),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("batch_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "entity_type IN ('artist', 'album', 'track')",
            name="ck_demo_catalog_row_entity_type",
        ),
    )

    app_role = validate_role_name(load_settings().db_app.user)
    for table in _APP_READABLE_TABLES:
        op.execute(f'GRANT SELECT ON {table} TO "{app_role}"')
    # Deliberadamente nada para melora_worker (ADR-0004 §7.1): ver docstring
    # del módulo.


def downgrade() -> None:
    for table in reversed(_CREATED_TABLES):
        op.drop_table(table)
