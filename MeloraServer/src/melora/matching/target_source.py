"""De una pista del catálogo al objetivo que el resolvedor sabe buscar.

M11 recibe un `MatchTarget` -- título, artistas, álbum, duración, explicit -- y
nunca preguntó de dónde venía. Venía de ninguna parte: nada en producción
llamaba a `resolve()`. Esta es la pieza que faltaba, y es de M12.

**La duración se convierte aquí, y es el único sitio.** El catálogo la guarda en
milisegundos (`track.duration_ms_canonical`, ADR-0001) y el resolvedor la
compara en segundos con un margen de 3. Un redondeo mal hecho aquí costaría
degradaciones que el motor no merece: el error de un segundo es la tercera parte
del margen. Se redondea al más cercano, no se trunca.

**Por qué el álbum puede faltar.** Una pista puede no estar en ningún álbum
-- un single suelto --, y entonces el objetivo va sin álbum, que es un caso que
§5.5 contempla: el álbum solo puntúa, nunca filtra.

Si la pista está en varios álbumes se toma **aquel en el que aparece más al
principio**, con el título como desempate. Es un criterio arbitrario pero
estable: lo único que garantiza es que dos ejecuciones devuelven lo mismo, no
que sea la edición original. Aquí decía que lo era (CR-9), y el `ORDER BY` no
hace eso: ordena por posición *dentro* de cada álbum, así que gana cualquier
disco donde la pista sea la primera -- típicamente un single o un recopilatorio
antes que el álbum de estudio. El impacto está acotado desde D-111, porque el
álbum ya solo puntúa y no degrada; si alguna vez hace falta la edición original
de verdad, hay que ordenar por `al.release_date`.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.matching.models import MatchTarget
from melora.platform.errors import DatabaseUnavailableError, MeloraError


class UnknownTrackError(MeloraError):
    """La pista no existe, o fue fusionada en otra.

    Las dos producen el mismo error a propósito: una pista fusionada ya no es
    una identidad que se pueda resolver (ADR-0001 §9), y distinguirlas en la
    capa HTTP le contaría a quien pregunta más de lo que necesita saber.
    """


#: El objetivo, en una consulta. Los artistas en el orden del catálogo y con el
#: principal primero, porque §5.4 distingue «el artista principal» de «un
#: artista invitado» y el orden es lo que lo dice.
#:
#: `explicitness` del catálogo es un enum textual; el resolvedor quiere un
#: booleano o nada. `unknown` tiene que llegar como `None` y no como `False`:
#: §13.2 degrada el **desacuerdo** explicit/clean, y un `False` inventado
#: convertiría «no se sabe» en un desacuerdo con cualquier candidato explícito.
_SELECT_TARGET_SQL = text(
    """
    SELECT
        t.title,
        t.duration_ms_canonical,
        CASE t.explicitness
            WHEN 'explicit' THEN true
            WHEN 'clean' THEN false
            ELSE NULL
        END AS explicit,
        (
            SELECT array_agg(a.name ORDER BY ta.position)
            FROM track_artist ta
            JOIN artist a ON a.id = ta.artist_id
            WHERE ta.track_id = t.id
        ) AS artists,
        (
            SELECT al.title
            FROM album_track at2
            JOIN album al ON al.id = at2.album_id
            WHERE at2.track_id = t.id
            ORDER BY at2.disc_no, at2.track_no, al.title
            LIMIT 1
        ) AS album
    FROM track t
    WHERE t.id = :track_id AND t.merged_into_id IS NULL
    """
)


class MatchTargetSource:
    """Lee el objetivo de matching del catálogo compartido.

    Sin filtro por usuario, y es correcto: el catálogo es estado de instancia
    (D-03), no privado. Lo que **sí** es privado es quién pidió resolver qué, y
    eso lo guarda el expediente (`matching/store.py`), no esto.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def target_for(self, track_id: UUID) -> MatchTarget:
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_TARGET_SQL, {"track_id": track_id})
                ).mappings().one_or_none()
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la pista del catálogo."
            ) from exc

        if row is None:
            raise UnknownTrackError(f"La pista {track_id} no existe.")

        return MatchTarget(
            title=row["title"],
            artists=tuple(row["artists"] or ()),
            album=row["album"],
            # Milisegundos a segundos, al más cercano. Truncar costaría hasta un
            # segundo de los tres que tiene el margen de §13.1.
            duration_s=round(row["duration_ms_canonical"] / 1000),
            explicit=row["explicit"],
        )
