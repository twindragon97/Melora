"""Arriendo del reclamo del grafo, separado del plazo de refresco.

Revision ID: 0092_graph_claim_lease
Revises: 0091_listenbrainz_state

### Que hace

El reclamo de una fila pendiente del grafo escribia su arriendo en `*_next_due_at`, que es la misma columna con la
que se decide si una fila de ListenBrainz esta caducada. Reclamar una fila caducada la volvia legible, y una
peticion fallida la dejaba legible otros dias mas. Se anaden columnas de arriendo propias, `timestamptz NULL`:

- `graph_artist.similar_claimed_until`, `tags_claimed_until` y `top_tracks_claimed_until`: una por capacidad,
  porque el reclamo es por capacidad y un arriendo comun bloquearia las otras dos.
- `graph_tag.claimed_until`.

`*_next_due_at` pasa a escribirlo solo quien guarda un resultado; el arriendo lo escribe el reclamo y lo limpia ese
mismo guardado. Las filas existentes quedan con arriendo NULL (sin reclamar).

### Permisos

El worker tiene `SELECT, INSERT, UPDATE, DELETE` sobre toda la tabla (no por columna), asi que las columnas nuevas
le llegan solas. La API no las necesita y no las lee.

### Idempotencia y downgrade

La autorreparacion de la restauracion puede reaplicar la cabeza: `ADD COLUMN IF NOT EXISTS`. El `downgrade` quita
las columnas con `IF EXISTS`; es estado transitorio.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0092_graph_claim_lease"
down_revision: Union[str, None] = "0091_listenbrainz_state"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LEASE_COLUMNS = (
    ("graph_artist", "similar_claimed_until"),
    ("graph_artist", "tags_claimed_until"),
    ("graph_artist", "top_tracks_claimed_until"),
    ("graph_tag", "claimed_until"),
)


def upgrade() -> None:
    for table, column in _LEASE_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} timestamptz NULL")


def downgrade() -> None:
    for table, column in _LEASE_COLUMNS:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
