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
job no terminal (el mismo criterio que `acquisition.store.find_own_active_jobs`:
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

from melora.acquisition.bulk_store import find_own_live_items_by_track
from melora.acquisition.models import JobState, OwnJobProgress
from melora.acquisition.own_pause import read_is_paused
from melora.acquisition.progress_projection import live_progress_of_own_jobs
from melora.acquisition.store import (
    OwnActiveJob,
    find_own_active_jobs,
    find_own_previous_failures,
)
from melora.acquisition.visible_tracks import ON_YOUR_SERVER_CONDITION_SQL
from melora.catalog.availability import (
    PlayableAsset,
    TrackAvailability,
    load_playable_assets,
    load_track_availability,
)
from melora.catalog.normalization import normalize_v1
from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    RowAvailability,
    RowAvailabilityInputs,
    can_reprioritize_own,
    derive_row_availability,
    own_batch_item_phase,
    own_job_phase,
    strongest_batch_item_phase,
)
from melora.matching.store import find_pending_track_ids
from melora.realtime.progress_cache import ProgressCache

MAX_LOCAL_TRACK_LIMIT = 20

# D-150 en un solo sitio: lo reutiliza el filtro de resultados externos (S13)
# para decidir qué pista del catálogo se pinta como local. Espera el alias `t`
# para `track` y el parámetro `:user_id`.
NOT_MERGED_CONDITION_SQL = "t.merged_into_id IS NULL"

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
    #: Falso si el estado de la fila viene sólo de un item de lote: sin job propio
    #: no hay `cancel_own_request` que anunciar (m14 §19.1).
    has_own_active_job: bool = True
    can_reprioritize_own: bool = False
    download_progress: OwnJobProgress | None = None


async def search_local_tracks(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    query: str,
    limit: int,
    progress_cache: ProgressCache | None = None,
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
        connection,
        user_id=user_id,
        track_ids=[row.track_id for row in rows],
        progress_cache=progress_cache,
    )
    return [
        LocalTrackHit(
            track_id=row.track_id,
            similarity=float(row.similarity),
            availability=projections[row.track_id].availability,
            audio=projections[row.track_id].audio,
            has_own_active_job=projections[row.track_id].has_own_active_job,
            can_reprioritize_own=projections[row.track_id].can_reprioritize_own,
            download_progress=projections[row.track_id].download_progress,
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class TrackProjection:
    """Disponibilidad y audio de una pista **para quien mira** (sin puntuación)."""

    availability: RowAvailability
    audio: PlayableAsset | None
    has_own_active_job: bool = True
    #: La fila está en cola y rotar su lote la mueve (`reprioritize_own`).
    can_reprioritize_own: bool = False
    #: Bytes del job propio vivo; la fila sólo los publica si está `downloading`.
    download_progress: OwnJobProgress | None = None


def strongest_own_item_phase(items: list[tuple[str, str | None]]) -> OwnBatchItemPhase | None:
    phases = [own_batch_item_phase(state, reason) for state, reason in items]
    return strongest_batch_item_phase([phase for phase in phases if phase is not None])


def _state_of(job: OwnActiveJob | None) -> JobState | None:
    return job.visible_state if job is not None else None


async def load_track_projections(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    track_ids: list[UUID],
    progress_cache: ProgressCache | None = None,
) -> dict[UUID, TrackProjection]:
    """La proyección de cada pista; también la usa la página externa de álbum (S21)."""
    availability_by_track = await load_track_availability(connection, track_ids)
    playable_by_track = await load_playable_assets(connection, track_ids)
    own_jobs = await find_own_active_jobs(connection, user_id=user_id, track_ids=track_ids)
    own_progress = await live_progress_of_own_jobs(connection, own_jobs, progress_cache)
    # Misma fuente que la fila de `GET /albums/{id}` (`OwnTrackAcquisitionStates`):
    # un solo criterio de «intento fallido propio», no una segunda definición.
    previously_failed = await find_own_previous_failures(
        connection, user_id=user_id, track_ids=track_ids
    )
    # Pick de identidad abierto y ítem de lote vivos, **solo del usuario** (D-83).
    pending_pick_track_ids = await find_pending_track_ids(
        connection, user_id=user_id, track_ids=track_ids
    )
    own_items = await find_own_live_items_by_track(
        connection, user_id=user_id, track_ids=track_ids
    )
    user_is_paused = bool(await read_is_paused(connection, user_id=user_id))
    projections: dict[UUID, TrackProjection] = {}
    for track_id in track_ids:
        own_job = own_jobs.get(track_id)
        job_phase = own_job_phase(_state_of(own_job))
        batch_phase = strongest_own_item_phase(own_items.get(track_id, []))
        availability = derive_row_availability(
            RowAvailabilityInputs(
                shared_availability=availability_by_track.get(
                    track_id, TrackAvailability.METADATA_ONLY
                ),
                has_own_pending_pick=track_id in pending_pick_track_ids,
                own_active_job_phase=job_phase,
                own_last_attempt_failed=track_id in previously_failed,
                own_batch_item_phase=batch_phase,
            )
        )
        projections[track_id] = TrackProjection(
            availability=availability,
            audio=playable_by_track.get(track_id),
            has_own_active_job=job_phase is not None,
            can_reprioritize_own=can_reprioritize_own(
                availability,
                own_active_job_phase=job_phase,
                own_job_is_rotatable=own_job is not None and own_job.is_rotatable,
                own_batch_item_phase=batch_phase,
                user_is_paused=user_is_paused,
            ),
            download_progress=own_progress.get(track_id),
        )
    return projections
