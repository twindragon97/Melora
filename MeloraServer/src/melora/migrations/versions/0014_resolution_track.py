"""El expediente dice a qué pista del catálogo se refiere.

Revision ID: 0014_resolution_track
Revises: 0013_matching_video_stage
Create Date: 2026-10-06

M12. `match_resolution` guardaba los metadatos del objetivo -- título, artistas,
álbum, duración -- pero no **qué pista** del catálogo era. Y `source_reference`
no sirve: `0011` lo define como texto opaco que el resolvedor no interpreta
(invariante 6), para un `spotify:track:…` o un id de Last.fm.

Sin ese enlace, M12 no se puede construir sin abrir un agujero. La elección
tiene que escribir `track_recording(track_id, video_id)`, y `track_id` tendría
que venir de algún sitio: si lo manda el cliente, cualquiera puede afirmar la
identidad de **otra** pista -- la pool es global (D-03), así que eso contamina la
biblioteca de todos --, y comprobarlo exigiría volver a mirar el objetivo contra
el catálogo en cada elección. El expediente lo sabe desde que se crea; que lo
diga es lo correcto.

### Nullable, y no por comodidad

Un expediente puede nacer **antes** de que la pista exista en el catálogo: una
importación de Spotify que resuelve metadatos sueltos (`request_kind='import'`).
Esos van sin `track_id` y no se pueden elegir, que es exactamente lo que
significa: todavía no hay identidad a la que atribuir nada.

### `ON DELETE RESTRICT`, como la auditoría

Mismo razonamiento que ADR-0006 §13.3 con `audit_event`: si borrar una pista
dejara expedientes apuntando a la nada, se perdería la evidencia de por qué se
asoció una grabación, que es la invariante 4. Con `RESTRICT`, el borrado **falla**
en vez de vaciar el expediente en silencio, y el fallo es la señal.

Hoy no se borran pistas -- se fusionan, y `track.merged_into_id` lo registra
(ADR-0001 §9) --, así que esto no bloquea nada. Queda dicho para M24a, que es
quien tendrá que decidir qué pasa con los expedientes de una pista fusionada:
el camino correcto **no** es relajar este `RESTRICT`, es reatribuirlos a la
pista superviviente.

### El índice parcial, que es lo que hace idempotente pulsar descargar

Pulsar descargar dos veces no puede abrir dos expedientes pendientes para la
misma pista: serían dos preguntas idénticas al mismo usuario, y seis llamadas
más a YouTube Music por nada. El índice lo impide **en la base**, no en el
código, porque dos peticiones simultáneas pasarían cualquier comprobación
previa en Python.

Solo sobre `needs_choice`: los expedientes ya resueltos son histórico y puede
haber varios por pista -- una corrección administrativa crea otro (M24a) --, y
lo que no puede haber es dos preguntas abiertas a la vez.

`requested_by_user_id` entra en el índice porque las solicitudes son por usuario
(D-110 punto 6). Y como PostgreSQL no considera iguales dos `NULL` en un índice
único, los expedientes sin dueño -- las importaciones de sistema -- quedan fuera
de esta protección; es correcto, porque ésos no le preguntan a nadie.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014_resolution_track"
down_revision: Union[str, None] = "0013_matching_video_stage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PENDING_STATE = "needs_choice"


def upgrade() -> None:
    op.add_column("match_resolution", sa.Column("track_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_match_resolution_track",
        "match_resolution",
        "track",
        ["track_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Para «dame el expediente de esta pista» sin recorrer la tabla.
    op.create_index(
        "ix_match_resolution_track",
        "match_resolution",
        ["track_id"],
        postgresql_where=sa.text("track_id IS NOT NULL"),
    )
    op.create_index(
        "uq_match_resolution_pending_per_track",
        "match_resolution",
        ["track_id", "requested_by_user_id"],
        unique=True,
        postgresql_where=sa.text(f"state = '{_PENDING_STATE}' AND track_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_match_resolution_pending_per_track", table_name="match_resolution")
    op.drop_index("ix_match_resolution_track", table_name="match_resolution")
    op.drop_constraint("fk_match_resolution_track", "match_resolution", type_="foreignkey")
    op.drop_column("match_resolution", "track_id")
