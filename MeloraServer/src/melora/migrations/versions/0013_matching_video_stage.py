"""Admite la etapa C -- el estante de vídeos -- en el expediente de matching.

Revision ID: 0013_matching_video_stage
Revises: 0012_matching_privileges
Create Date: 2026-10-06

Defecto de M11 encontrado **al empezar M12**, y por ninguno de sus tres gates.

La revisión de código (CR-3) encontró que la fusión de etapas no existía y que
faltaban dos de las cuatro búsquedas del baseline. Al añadirlas llegó
`Stage.VIDEO_SEARCH`, y la migración `0011` ya estaba escrita: su `_STAGES`
seguía siendo `("search", "album_rescue")`.

Así que cualquier expediente con un candidato del estante de vídeos **falla al
guardarse**, con una violación de `ck_match_candidate_stage`. Y como `store.save`
va a propósito en la misma transacción que la operación que lo motivó -- para que
no queden expedientes huérfanos ni acciones sin rastro --, lo que se cae no es el
expediente: es la operación entera.

No había datos mal porque nada en producción llamaba todavía a `resolve()`. El
agujero era latente y se abría en el momento en que M12 conectara la primera
ruta, que es justo lo que viene ahora. Y no era un caso raro de los que se
pueden dejar para después: la etapa C solo corre cuando el estante de canciones
no devuelve **nada**, es decir, exactamente en las pistas difíciles, que son las
que acaban en «Needs your pick».

### Por qué dos constraints y no uno

`stage` en `match_candidate` dice de dónde salió cada candidato.
`resolved_by_stage` en `match_resolution` dice qué etapa resolvió. Las dos se
escribieron contra la misma tupla y las dos tenían el mismo hueco.

### Lo que impide que vuelva a pasar

`tests/architecture/test_enums_match_check_constraints.py` (AT-11) compara cada
enum del dominio con la tupla de su migración. Añadir un miembro sin tocar el
esquema es ahora un fallo de esa prueba, no un fallo en producción tres
milestones más tarde. Importa ya: M12 va a usar `dismissed` y `expired`, que
`0011` dejó preparados, y va a tocar `request_kind`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0013_matching_video_stage"
down_revision: Union[str, None] = "0012_matching_privileges"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Las tres etapas del resolvedor (`matching/models.py`, `Stage`). La etapa A
#: (búsqueda sin filtro) y la B (estante de canciones) se fusionan y se guardan
#: las dos como `search`: lo que se cuenta aparte es de qué **estante** salió el
#: candidato, no cuál de las dos consultas lo trajo.
_STAGES = ("search", "video_search", "album_rescue")
_STAGES_BEFORE = ("search", "album_rescue")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


def _replace_stage_constraints(stages: tuple[str, ...]) -> None:
    op.drop_constraint("ck_match_candidate_stage", "match_candidate", type_="check")
    op.create_check_constraint(
        "ck_match_candidate_stage", "match_candidate", _in_list("stage", stages)
    )
    op.drop_constraint("ck_match_resolution_stage", "match_resolution", type_="check")
    op.create_check_constraint(
        "ck_match_resolution_stage",
        "match_resolution",
        f"resolved_by_stage IS NULL OR {_in_list('resolved_by_stage', stages)}",
    )


def upgrade() -> None:
    _replace_stage_constraints(_STAGES)


def downgrade() -> None:
    # Volver atrás con filas de `video_search` ya escritas fallaría al validar
    # el constraint, y es lo correcto: perder la etapa de un candidato rompería
    # la invariante 4 -- que toda decisión automática sea reproducible desde lo
    # guardado --, y un `downgrade` que la rompa en silencio es peor que uno que
    # se niegue. Para bajar de verdad hay que decidir antes qué se hace con esas
    # filas, y esa decisión no cabe en una migración.
    _replace_stage_constraints(_STAGES_BEFORE)
