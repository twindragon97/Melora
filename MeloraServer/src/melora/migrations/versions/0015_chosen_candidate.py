"""Qué eligió la persona, y que una conjetura no pueda pisar su decisión.

Revision ID: 0015_chosen_candidate
Revises: 0014_resolution_track
Create Date: 2026-10-06

Dos hallazgos de la auditoría de seguridad de M12, F1 y F3, y los dos son sobre
la pool de audio **global** (D-03): ahí un error no estropea una biblioteca,
estropea la de todos los usuarios del servidor.

### F3 — de una elección manual no quedaba qué se eligió

`choose` escribía solo `state` y `updated_at`. El expediente guarda **todos** los
candidatos, y el elegido automáticamente se reconoce por `rank = 0`; pero en una
elección manual el `rank` lo puso el resolvedor, no la persona. Así que el único
sitio donde vivía el vídeo elegido a mano era `track_recording.video_id`, una
fila **mutable**.

Resultado: con un expediente de tres candidatos y una entrada de auditoría que
dice `confirmed`, no se podía reconstruir cuál de los tres eligió el usuario si
la pool ya se había sobreescrito. Para investigar una contaminación -- «¿quién
metió esta grabación y cuál dijo que era?» -- eso es exactamente el dato que
falta, y es la invariante 4 (toda decisión reproducible desde lo guardado) roto
justo en el camino humano.

Y el docstring de `ChangeSummary.match_chosen` afirmaba que «el expediente
guarda el candidato elegido». No lo guardaba. Cuarto comentario de este proyecto
que promete lo que el código no hace.

`chosen_video_id` se escribe en la misma transacción que la elección y queda
`UPDATE`-able solo en esa columna, como `state`: es parte de la decisión, no del
objetivo. No se usa una clave ajena a `match_candidate` para no atar la
evidencia a una fila que una purga futura podría querer mover.

### F1 — una afirmación automática podía pisar una humana

`record_confirmed_match` hacía `ON CONFLICT (track_id) DO UPDATE` sin condición,
y `request` solo cortaba cuando había un expediente **pendiente**. Como 28 de
cada 30 pistas se resuelven solas, no queda pendiente casi nunca: cada nuevo
`POST /resolution` volvía a resolver y sobreescribía `video_id` y `confidence`.

Lo peor: un `matched_manual` que una persona revisó quedaba degradado a
`matched_auto` apuntando a lo que YouTube Music devolviera ese día. Cualquier
usuario deshacía la revisión de otro pulsando descargar otra vez, y sin dejar
rastro, porque el camino automático no escribía auditoría.

La precedencia se fija **en la base** y no solo en el código: `asserted` (lo que
afirma un administrador, M24a) manda sobre `matched_manual` (lo que eligió una
persona), que manda sobre `matched_auto` (una conjetura). La función la aplica
el `ON CONFLICT`, así que no depende de que quien escriba se acuerde.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0015_chosen_candidate"
down_revision: Union[str, None] = "0014_resolution_track"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: De menos a más autoridad. Un valor más alto no puede ser pisado por uno más
#: bajo. Igual que `_STAGES` en `0013`: la lista vive en la migración porque es
#: el esquema quien la hace cumplir, y AT-11 compara el enum de Python con ella.
_CONFIDENCE_RANK = (
    ("matched_auto", 1),
    ("matched_manual", 2),
    ("asserted", 3),
)

_RANK_SQL = "\n".join(
    f"        WHEN {value!r} THEN {rank}" for value, rank in _CONFIDENCE_RANK
)


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)

    # --- F3: qué eligió la persona ------------------------------------------
    op.add_column(
        "match_resolution", sa.Column("chosen_video_id", sa.Text(), nullable=True)
    )
    op.create_check_constraint(
        "ck_match_resolution_chosen_only_when_resolved",
        "match_resolution",
        "chosen_video_id IS NULL OR state IN ('resolved_auto', 'resolved_manual')",
    )
    op.execute(f'GRANT UPDATE (chosen_video_id) ON match_resolution TO "{app_role}"')

    # --- F1: la precedencia de confianza, aplicada por la base --------------
    op.execute(
        f"""
        CREATE FUNCTION confidence_rank(confidence text) RETURNS integer
        LANGUAGE sql IMMUTABLE AS $$
        SELECT CASE confidence
{_RANK_SQL}
            ELSE 0
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS confidence_rank(text)")
    op.drop_constraint(
        "ck_match_resolution_chosen_only_when_resolved",
        "match_resolution",
        type_="check",
    )
    op.drop_column("match_resolution", "chosen_video_id")
