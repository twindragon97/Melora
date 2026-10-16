"""Búsqueda local de pistas, «On your server» (M7 S11, ADR-0020 §3.2 y §3.4).

Vive en `interfaces/http/` por la misma razón que `track_row.py`: combina el
catálogo compartido con lo que es **del usuario que mira** (su solicitud viva),
y esa composición es del read model por petición (ADR-0003 frontera 3). No
importa FastAPI. El endpoint es S14; esto es solo la función de consulta.

**Una sola normalización.** La consulta se normaliza con `normalize_v1` en Python
y se compara con `<%` y `word_similarity()` contra las columnas `*_normalized`, que se
escribieron con esa misma función. `normalize_v1` conserva los acentos (está
congelada, ADR-0001 §3), así que además se aplica `immutable_unaccent` (`0018`) a
**los dos lados**: al parámetro y a la columna. Nada de `lower` de PostgreSQL, que
da un texto distinto de `casefold`. El GIN de `0018` es sobre
`immutable_unaccent(columna)`, la misma expresión que la consulta.

**Quién sale (D-150).** Una pista sale solo si es `AVAILABLE` (algún `audio_asset`
`available`) **o** el usuario que mira tiene una solicitud propia viva sobre un
job no terminal (el mismo criterio que `acquisition.store.find_own_active_job_states`:
`job_requester.state IN ('active', 'paused')` y job no terminal; no hay otra
definición de «relación propia viva» en el código). Una pista de otro usuario sin
audio, o con un asset en `downloading`, no sale: saldrá como resultado externo.

**Orden (ADR-0020 §3.4).** Solo por similitud descendente, con desempate por
`track.id`. Nunca `created_at`, popularidad ni número de solicitudes: cualquiera
de esos órdenes convertiría la posición de una fila en actividad de otros.
La puntuación de una pista es la mayor de sus tres fuentes (título, algún
artista, algún álbum).

**Por qué `word_similarity` y no `similarity`.** La búsqueda se lanza al teclear
(D-146), así que un prefijo tiene que casar. Medido en `melora_ci`: contra
«thunderstruck», `similarity('thund')` = 0.33 y `word_similarity` = 0.83; contra
«metallica», «metal» da 0.45 frente a 0.83; contra «thunder…», «thunder» da 0.47
frente a 0.88. Con `similarity` (umbral 0.3) los prefijos cortos rozan el umbral o quedan por
debajo. El umbral es el `pg_trgm.word_similarity_threshold` de la sesión (0.6 por
defecto), que no se toca; el GIN `gin_trgm_ops` de `0018` sirve el operador `<%`.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.store import (
    TERMINAL_STATES_SQL,
    find_own_active_job_states,
    find_own_previous_failures,
)
from melora.catalog.availability import (
    PlayableAsset,
    TrackAvailability,
    load_playable_assets,
    load_track_availability,
)
from melora.catalog.normalization import normalize_v1
from melora.interfaces.http.track_row import (
    RowAvailability,
    RowAvailabilityInputs,
    derive_row_availability,
    own_job_phase,
)

MAX_LOCAL_TRACK_LIMIT = 20

# D-150 en un solo sitio: lo reutiliza el filtro de resultados externos (S13)
# para decidir qué pista del catálogo se pinta como local. Espera el alias `t`
# para `track` y el parámetro `:user_id`.
NOT_MERGED_CONDITION_SQL = "t.merged_into_id IS NULL"

ON_YOUR_SERVER_CONDITION_SQL = (
    "("
    "  EXISTS ("
    "    SELECT 1 FROM track_asset tas JOIN audio_asset aas ON aas.id = tas.asset_id "
    "    WHERE tas.track_id = t.id AND aas.state = 'available'"
    "  ) OR EXISTS ("
    "    SELECT 1 FROM acquisition_job j JOIN job_requester jr ON jr.job_id = j.id "
    "    WHERE j.track_id = t.id AND jr.user_id = :user_id "
    "      AND jr.state IN ('active', 'paused') "
    f"      AND j.state NOT IN ({TERMINAL_STATES_SQL})"
    "  )"
    ")"
)

# Candidatos por las tres columnas con índice GIN (`0018`); `max` por pista
# porque una misma pista puede casar por título y por artista a la vez. El
# filtro de D-150 va antes del `LIMIT` para que las 20 filas sean las 20 que el
# usuario puede ver, no 20 de las que luego se descartan.
_LOCAL_TRACK_SEARCH_SQL = text(
    "WITH candidate AS ("
    "  SELECT t.id AS track_id, "
    "    word_similarity(immutable_unaccent(:q), immutable_unaccent(t.title_normalized)) AS score "
    "  FROM track t "
    "  WHERE immutable_unaccent(:q) <% immutable_unaccent(t.title_normalized) "
    "  UNION ALL "
    "  SELECT ta.track_id, "
    "    word_similarity(immutable_unaccent(:q), immutable_unaccent(a.name_normalized)) "
    "  FROM artist a JOIN track_artist ta ON ta.artist_id = a.id "
    "  WHERE immutable_unaccent(:q) <% immutable_unaccent(a.name_normalized) "
    "  UNION ALL "
    "  SELECT at.track_id, "
    "    word_similarity(immutable_unaccent(:q), immutable_unaccent(al.title_normalized)) "
    "  FROM album al JOIN album_track at ON at.album_id = al.id "
    "  WHERE immutable_unaccent(:q) <% immutable_unaccent(al.title_normalized)"
    "), best AS ("
    "  SELECT track_id, max(score) AS score FROM candidate GROUP BY track_id"
    ") "
    "SELECT t.id AS track_id, best.score AS similarity "
    "FROM best JOIN track t ON t.id = best.track_id "
    f"WHERE {NOT_MERGED_CONDITION_SQL} AND {ON_YOUR_SERVER_CONDITION_SQL} "
    "ORDER BY best.score DESC, t.id ASC "
    "LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class LocalTrackHit:
    """Una pista local encontrada, con su proyección **para quien busca**.

    `availability` es la escalera de ADR-0011 §10.2; `audio` es `None` salvo que
    haya asset reproducible. Los metadatos de la fila los compone S14 con el
    resto de la respuesta; aquí solo hay lo que decide quién sale y en qué orden.
    """

    track_id: UUID
    similarity: float
    availability: RowAvailability
    audio: PlayableAsset | None


async def search_local_tracks(
    connection: AsyncConnection, *, user_id: UUID, query: str, limit: int
) -> list[LocalTrackHit]:
    """Pistas de «On your server» que casan con `query`, mejores primero.

    `query` ya llega recortado y acotado a 200 caracteres (S14); aquí solo se
    normaliza. Una consulta que normaliza a vacío no casa con nada.
    """
    normalized_query = normalize_v1(query)
    if not normalized_query:
        return []
    bounded_limit = max(1, min(limit, MAX_LOCAL_TRACK_LIMIT))

    rows = (
        await connection.execute(
            _LOCAL_TRACK_SEARCH_SQL,
            {"q": normalized_query, "user_id": user_id, "limit": bounded_limit},
        )
    ).all()
    if not rows:
        return []

    projections = await load_track_projections(
        connection, user_id=user_id, track_ids=[row.track_id for row in rows]
    )
    return [
        LocalTrackHit(
            track_id=row.track_id,
            similarity=float(row.similarity),
            availability=projections[row.track_id].availability,
            audio=projections[row.track_id].audio,
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class TrackProjection:
    """Disponibilidad y audio de una pista **para quien mira** (sin puntuación)."""

    availability: RowAvailability
    audio: PlayableAsset | None


async def load_track_projections(
    connection: AsyncConnection, *, user_id: UUID, track_ids: list[UUID]
) -> dict[UUID, TrackProjection]:
    """La proyección de cada pista; también la usa la página externa de álbum (S21)."""
    availability_by_track = await load_track_availability(connection, track_ids)
    playable_by_track = await load_playable_assets(connection, track_ids)
    own_states = await find_own_active_job_states(
        connection, user_id=user_id, track_ids=track_ids
    )
    # Misma fuente que la fila de `GET /albums/{id}` (`OwnTrackAcquisitionStates`):
    # un solo criterio de «intento fallido propio», no una segunda definición.
    previously_failed = await find_own_previous_failures(
        connection, user_id=user_id, track_ids=track_ids
    )
    return {
        track_id: TrackProjection(
            availability=derive_row_availability(
                RowAvailabilityInputs(
                    shared_availability=availability_by_track.get(
                        track_id, TrackAvailability.METADATA_ONLY
                    ),
                    # Fijo en `False` también en la biblioteca (`routes/catalog.py`):
                    # el pick pendiente es del matching y aún no tiene fuente.
                    has_own_pending_pick=False,
                    own_active_job_phase=own_job_phase(own_states.get(track_id)),
                    own_last_attempt_failed=track_id in previously_failed,
                )
            ),
            audio=playable_by_track.get(track_id),
        )
        for track_id in track_ids
    }
