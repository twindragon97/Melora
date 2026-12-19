"""Estado de salud de ListenBrainz por capacidad.

Revision ID: 0091_listenbrainz_state
Revises: 0090_graph_table_names

### Que hace

Crea `listenbrainz_instance_state`: una fila por capacidad del grafo (`similar_artists`, `artist_tags`,
`artist_top_tracks`, `tag_tracks`, `track_duration`) con los fallos consecutivos, desde cuando fallan, el ultimo
exito y el motivo del ultimo fallo. Es estado de instancia, sin usuario. Sirve para decidir que un fallo es
sostenido y dejar de pedir esa capacidad, y para la pantalla de proveedores.

### Permisos

El worker lee y escribe (anota exitos y fallos); la API solo lee. Sin `DELETE`: las filas se sobrescriben.

### Idempotencia y downgrade

La autorreparacion de la restauracion puede reaplicar la cabeza: la tabla se crea con `IF NOT EXISTS` y los
`GRANT` son repetibles. El `downgrade` borra la tabla con `IF EXISTS`; es estado reconstruible.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0091_listenbrainz_state"
down_revision: Union[str, None] = "0090_graph_table_names"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LISTENBRAINZ_CAPABILITIES = (
    "similar_artists",
    "artist_tags",
    "artist_top_tracks",
    "tag_tracks",
    "track_duration",
)
_FAILURE_REASONS = ("unavailable", "rate_limited", "token_rejected", "malformed", "too_large")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    worker_role = validate_role_name(load_settings().db_worker.user)

    op.execute(
        "CREATE TABLE IF NOT EXISTS listenbrainz_instance_state ("
        "capability text NOT NULL, "
        "consecutive_failures integer NOT NULL DEFAULT 0, "
        "failing_since timestamptz NULL, "
        "last_success_at timestamptz NULL, "
        "last_failure_reason text NULL, "
        "CONSTRAINT pk_listenbrainz_instance_state PRIMARY KEY (capability), "
        "CONSTRAINT ck_listenbrainz_instance_state_capability "
        f"CHECK (capability IN ({_in_list(_LISTENBRAINZ_CAPABILITIES)})), "
        "CONSTRAINT ck_listenbrainz_instance_state_failures CHECK (consecutive_failures >= 0), "
        "CONSTRAINT ck_listenbrainz_instance_state_reason "
        f"CHECK (last_failure_reason IS NULL OR last_failure_reason IN ({_in_list(_FAILURE_REASONS)}))"
        ")"
    )
    op.execute(f'GRANT SELECT ON listenbrainz_instance_state TO "{app_role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON listenbrainz_instance_state TO "{worker_role}"')


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS listenbrainz_instance_state")
