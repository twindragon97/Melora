"""Vista previa del merge de dos pistas o de dos artistas (M24d S6c, spec m24d-merge §2.2, §4.3, §4.5 y §5.3).

Es lo que alimenta la pantalla de comparar. Dato de catálogo: ninguna consulta toca estado de usuario.

Lo que no puede divergir del merge de verdad (`catalog_merge_tracks`, 0071):

- `audio_outcome` usa el mismo predicado de «tiene audio» (`HAS_AUDIO_SQL`) y la misma precedencia: la
  superviviente, si no la absorbida, si no `none`.
- `cancels_download` es `download_cancelled` del merge: un job vivo de la absorbida en un estado que el
  merge cancela (`requested`, `resolving`, `queued`, `awaiting_pick`, `paused`) o en `downloading`, donde
  solo levanta la bandera pero también marca `download_cancelled`. `validating` se deja terminar (D-367) y
  **no** cuenta.

El servidor solo propone `suggested_survivor_id`; el merge usa el par que mande el cliente.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_queue import _RUNNING_STATES_SQL
from melora.catalog.duplicate_candidates import ARTIST_MBID_CONFLICT_SQL, ARTIST_MBID_CTES, HAS_AUDIO_SQL
from melora.matching.settings import DurationThresholds
from melora.platform.errors import DatabaseUnavailableError

#: El umbral de aviso de §5.3: el `exact_s` de la banda de duración del matching, en milisegundos.
WARNING_DELTA_MS = DurationThresholds().exact_s * 1000

#: Los estados de job de la absorbida con los que el merge marca `download_cancelled` (0071, paso 11).
_CANCELLED_BY_MERGE_SQL = "('requested', 'resolving', 'queued', 'awaiting_pick', 'paused', 'downloading')"

_DETAIL_SQL = text(
    "SELECT t.id, t.title, ar.name AS artist_name, t.duration_ms_canonical AS duration_ms, "
    "       t.version_type, t.version_label, t.explicitness, t.variant_key, t.created_at, "
    f"      {HAS_AUDIO_SQL} AS has_audio, "
    f"      EXISTS (SELECT 1 FROM acquisition_job j WHERE j.track_id = t.id "
    f"              AND j.state IN {_RUNNING_STATES_SQL}) AS is_downloading, "
    f"      EXISTS (SELECT 1 FROM acquisition_job j WHERE j.track_id = t.id "
    f"              AND j.state IN {_CANCELLED_BY_MERGE_SQL}) AS has_job_merge_cancels, "
    "       (SELECT r.video_id FROM track_recording r WHERE r.track_id = t.id) AS video_id, "
    "       coalesce((SELECT array_agg(fa.name ORDER BY tfa.position, fa.id) "
    "                 FROM track_artist tfa JOIN artist fa ON fa.id = tfa.artist_id "
    "                 WHERE tfa.track_id = t.id AND tfa.role = 'featured'), '{}') AS featured "
    "FROM track t JOIN artist ar ON ar.id = t.primary_artist_id "
    "WHERE t.id = ANY(:ids) AND t.merged_into_id IS NULL"
)
_ALBUMS_SQL = text(
    "SELECT att.track_id, al.id, al.title FROM album_track att JOIN album al ON al.id = att.album_id "
    "WHERE att.track_id = ANY(:ids) ORDER BY al.title, al.id"
)


@dataclass(frozen=True, slots=True)
class AlbumRef:
    id: UUID
    title: str


@dataclass(frozen=True, slots=True)
class TrackDetail:
    id: UUID
    title: str
    artist_name: str
    featured: list[str]
    duration_ms: int
    version_type: str
    version_label: str
    explicitness: str
    albums: list[AlbumRef]
    video_id: str | None
    has_audio: bool
    is_downloading: bool
    created_at: datetime
    variant_key: str
    has_job_merge_cancels: bool

    @property
    def audio_state(self) -> str:
        if self.has_audio:
            return "available"
        return "downloading" if self.is_downloading else "none"


@dataclass(frozen=True, slots=True)
class MergePreview:
    absorbed: TrackDetail
    survivor: TrackDetail
    audio_outcome: str
    cancels_download: bool
    warnings: list[str]
    suggested_survivor_id: UUID


def _audio_outcome(absorbed: TrackDetail, survivor: TrackDetail) -> str:
    if survivor.has_audio:
        return "keep_survivor"
    return "take_absorbed" if absorbed.has_audio else "none"


def _suggested_survivor(absorbed: TrackDetail, survivor: TrackDetail) -> UUID:
    """§5.3 (Q4, D-365): la que tiene audio; si empatan, la más antigua."""
    if absorbed.has_audio != survivor.has_audio:
        return (absorbed if absorbed.has_audio else survivor).id
    older = min((absorbed, survivor), key=lambda track: (track.created_at, track.id.bytes))
    return older.id


def _warnings(absorbed: TrackDetail, survivor: TrackDetail) -> list[str]:
    warnings = []
    if absorbed.variant_key != survivor.variant_key:
        warnings.append("variant_differs")
    if abs(absorbed.duration_ms - survivor.duration_ms) > WARNING_DELTA_MS:
        warnings.append("duration_over_3s")
    return warnings


@dataclass(frozen=True, slots=True)
class ArtistDetail:
    """Lo que la pantalla de comparar enseña de un artista (spec §2.2): identidad y recuentos de **catálogo**
    (D-363.4), nunca likes, seguidores ni escuchas."""

    id: UUID
    name: str
    youtube_channel_id: str | None
    mbid: str | None
    track_count: int
    album_count: int
    created_at: datetime

    @property
    def has_links(self) -> bool:
        return self.youtube_channel_id is not None or self.mbid is not None


@dataclass(frozen=True, slots=True)
class ArtistMergePreview:
    absorbed: ArtistDetail
    survivor: ArtistDetail
    blocked: str | None
    suggested_survivor_id: UUID


def _suggested_artist_survivor(absorbed: ArtistDetail, survivor: ArtistDetail) -> UUID:
    """§5.3 (D-365), en este orden: (1) la que tiene enlaces (MBID o canal de YouTube Music), (2) la de más
    pistas, (3) la más antigua. El `id` desempata solo para que el resultado sea determinista."""
    best = min(
        (absorbed, survivor),
        key=lambda artist: (not artist.has_links, -artist.track_count, artist.created_at, artist.id.bytes),
    )
    return best.id


# El `ORDER BY` del canal es para que la pantalla no cambie sola: no hay indice unico por artista para ese
# proveedor y el merge (paso 11d) mueve todas las referencias al superviviente, asi que puede haber varias.
# `mbid` es el identificador EFECTIVO (D-376), el mismo que usa el bloqueo: se lee de `ref_mbid` y
# `channel_mbid` (`ARTIST_MBID_CTES`) para que no haya dos nociones de «el identificador del artista». Manda la
# referencia `musicbrainz` sobre el que resuelve el canal, porque es la que mira la funcion del merge; dentro de
# cada origen, `ORDER BY mbid` hace determinista el caso de varios valores.
_ARTIST_DETAIL_SQL = text(
    f"WITH {ARTIST_MBID_CTES} "
    "SELECT a.id, a.name, a.created_at, "
    "       (SELECT r.external_id FROM artist_provider_ref r "
    "        WHERE r.artist_id = a.id AND r.provider = 'youtube_music' "
    "        ORDER BY r.external_id LIMIT 1) AS youtube_channel_id, "
    "       COALESCE( "
    "         (SELECT m.mbid FROM ref_mbid m WHERE m.artist_id = a.id ORDER BY m.mbid LIMIT 1), "
    "         (SELECT m.mbid FROM channel_mbid m WHERE m.artist_id = a.id ORDER BY m.mbid LIMIT 1) "
    "       ) AS mbid, "
    "       (SELECT count(*) FROM track t WHERE t.primary_artist_id = a.id AND t.merged_into_id IS NULL) "
    "         AS track_count, "
    "       (SELECT count(*) FROM album al WHERE al.primary_artist_id = a.id) AS album_count "
    "FROM artist a WHERE a.id = ANY(:ids) AND a.merged_into_id IS NULL"
)
# El predicado es el de la lista de candidatos, importado y no copiado (ver su comentario en
# `duplicate_candidates`). Es DELIBERADAMENTE más ancho que la función del merge, que rechaza (`P0M11`)
# comparando solo referencias: si la vista previa bloquea algo que la función habría aceptado, el administrador
# pierde un botón (lado seguro). Lo peligroso es lo contrario: enseñar «Merge» para un par que luego falla.
_ARTIST_MBID_CONFLICT_SQL = text(
    f"WITH {ARTIST_MBID_CTES} "
    f"SELECT {ARTIST_MBID_CONFLICT_SQL.format(first=':first_id', second=':second_id')} AS conflict"
)


class MergePreviewReader:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def preview_artists(self, *, absorbed_id: UUID, survivor_id: UUID) -> ArtistMergePreview | None:
        """`None` si alguno de los dos no existe o ya está fusionado."""
        try:
            async with self._engine.connect() as connection:
                rows = {
                    row["id"]: row
                    for row in (
                        await connection.execute(_ARTIST_DETAIL_SQL, {"ids": [absorbed_id, survivor_id]})
                    ).mappings()
                }
                if absorbed_id not in rows or survivor_id not in rows:
                    return None
                conflict = (
                    await connection.execute(
                        _ARTIST_MBID_CONFLICT_SQL, {"first_id": absorbed_id, "second_id": survivor_id}
                    )
                ).scalar_one()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError("No se pudo leer la vista previa del merge.") from exc

        def detail(artist_id: UUID) -> ArtistDetail:
            row = rows[artist_id]
            return ArtistDetail(
                id=artist_id,
                name=row["name"],
                youtube_channel_id=row["youtube_channel_id"],
                mbid=row["mbid"],
                track_count=int(row["track_count"]),
                album_count=int(row["album_count"]),
                created_at=row["created_at"],
            )

        absorbed, survivor = detail(absorbed_id), detail(survivor_id)
        return ArtistMergePreview(
            absorbed=absorbed,
            survivor=survivor,
            blocked="mbid_conflict" if conflict else None,
            suggested_survivor_id=_suggested_artist_survivor(absorbed, survivor),
        )

    async def preview_tracks(self, *, absorbed_id: UUID, survivor_id: UUID) -> MergePreview | None:
        """`None` si alguna de las dos no existe o ya está fusionada."""
        ids = [absorbed_id, survivor_id]
        try:
            async with self._engine.connect() as connection:
                rows = {
                    row["id"]: row
                    for row in (await connection.execute(_DETAIL_SQL, {"ids": ids})).mappings()
                }
                if absorbed_id not in rows or survivor_id not in rows:
                    return None
                albums: dict[UUID, list[AlbumRef]] = {track_id: [] for track_id in ids}
                for row in (await connection.execute(_ALBUMS_SQL, {"ids": ids})).mappings():
                    albums[row["track_id"]].append(AlbumRef(row["id"], row["title"]))
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError("No se pudo leer la vista previa del merge.") from exc

        def detail(track_id: UUID) -> TrackDetail:
            row = rows[track_id]
            return TrackDetail(
                id=track_id,
                title=row["title"],
                artist_name=row["artist_name"],
                featured=list(row["featured"]),
                duration_ms=row["duration_ms"],
                version_type=row["version_type"],
                version_label=row["version_label"],
                explicitness=row["explicitness"],
                albums=albums[track_id],
                video_id=row["video_id"],
                has_audio=row["has_audio"],
                is_downloading=row["is_downloading"],
                created_at=row["created_at"],
                variant_key=row["variant_key"],
                has_job_merge_cancels=row["has_job_merge_cancels"],
            )

        absorbed, survivor = detail(absorbed_id), detail(survivor_id)
        return MergePreview(
            absorbed=absorbed,
            survivor=survivor,
            audio_outcome=_audio_outcome(absorbed, survivor),
            cancels_download=absorbed.has_job_merge_cancels,
            warnings=_warnings(absorbed, survivor),
            suggested_survivor_id=_suggested_survivor(absorbed, survivor),
        )
