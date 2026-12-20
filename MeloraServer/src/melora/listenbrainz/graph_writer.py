"""Escritura del grafo compartido con lo que devuelve ListenBrainz/MusicBrainz, y reclamo de las filas pendientes.

Las tablas no llevan usuario: ninguna fila dice quién las pidió. Todo lo que se escribe o se reclama aquí es del
proveedor `listenbrainz`, fijado en el propio SQL y nunca como parámetro. Sin registros: nada sale a un log.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.providers.listenbrainz import ArtistTag, RecordingMetadata, SimilarArtist, TopRecording

STATUS_OK = "ok"
STATUS_EMPTY = "empty"

SIMILAR = "similar"
TAGS = "tags"
TOP_TRACKS = "top_tracks"

#: Refresco de una fila con datos; un vacío se reintenta antes.
LISTENBRAINZ_REFRESH = timedelta(days=30)
LISTENBRAINZ_EMPTY_REFRESH = timedelta(days=7)
#: Sólo se reclama un artista pedido (`last_used_at`) en este plazo. Mayor que el refresco de 30 días, para que un
#: artista en uso se renueve antes de que lo leído caduque (refresco más la gracia de 60 días), y lo bastante corto
#: para que uno que nadie pide deje de gastar peticiones.
LISTENBRAINZ_DEMAND_WINDOW = timedelta(days=45)
#: Tras un vacío que conservó las filas previas se reintenta pronto: el segundo vacío ya borra.
CONSERVED_RETRY = timedelta(hours=24)
#: Plazo de arrendamiento de una fila reclamada: si la petición falla o el proceso cae, vuelve a estar pendiente.
#: Vive aquí porque lo usan el lector y la evaluación de readiness, y esta no puede importar del worker.
CLAIM_LEASE = timedelta(hours=1)
#: Vigencia de una duración aprendida de las grabaciones top.
DURATION_TTL = timedelta(days=30)
#: Una clave más larga no cabe en el índice.
MAX_KEY_BYTES = 1200

SOURCE_TOP_RECORDINGS = "top_recordings"
SOURCE_RECORDING_METADATA = "recording_metadata"
SOURCE_MUSICBRAINZ_RECORDING = "musicbrainz_recording"

#: Etiquetas de más peso de un artista que quedan pendientes de leer sus grabaciones.
DEMANDED_TAGS_PER_ARTIST = 5


@dataclass(frozen=True, slots=True)
class ClaimedArtist:
    artist_key: str
    mbid: str


@dataclass(frozen=True, slots=True)
class ClaimedTag:
    tag_key: str
    #: El nombre original, el que se pide al servicio.
    tag_name: str


def replaces_rows(new_status: str, previous_status: str | None) -> bool:
    """Un vacío sobre datos `ok` conserva las filas hijas; el segundo vacío seguido ya las borra."""
    if new_status == STATUS_OK:
        return True
    return previous_status != STATUS_OK


def _fits_index(key: str) -> bool:
    return bool(key) and len(key.encode("utf-8")) <= MAX_KEY_BYTES


def _by_key(rows: Sequence[dict[str, object]]) -> list[dict[str, object]]:
    """Orden estable de escritura: dos escritores con claves comunes no se interbloquean."""
    return sorted(rows, key=lambda row: (str(row["artist_key"]), str(row["title_key"])))


def _valid_mbid(raw: str) -> str | None:
    try:
        return str(uuid.UUID(raw.strip()))
    except ValueError:
        return None


def similar_rows(
    artist_key: str, artists: Sequence[SimilarArtist]
) -> list[dict[str, object]]:
    """Filas de `graph_similar_artist`, ordenadas por clave del vecino.

    Un vecino con MBID inválido, sin clave que quepa o igual al propio artista se descarta. Si dos nombres
    normalizan a la misma clave gana el de mayor `match`. Los vecinos no se dejan como filas pendientes de
    `graph_artist`: eso haría recorrer el grafo entero; su MBID queda en `similar_external_id`.
    """
    best: dict[str, tuple[SimilarArtist, str]] = {}
    for artist in artists:
        mbid = _valid_mbid(artist.mbid)
        key = normalize_name(artist.name)
        if mbid is None or key == artist_key or not _fits_index(key):
            continue
        if key not in best or artist.score > best[key][0].score:
            best[key] = (artist, mbid)
    similar = [
        {
            "artist_key": artist_key,
            "similar_key": key,
            "similar_name": artist.name,
            "match": artist.score,
            "similar_external_id": mbid,
        }
        for key, (artist, mbid) in best.items()
    ]
    return sorted(similar, key=lambda row: str(row["similar_key"]))


def tag_rows(artist_key: str, tags: Sequence[ArtistTag]) -> list[dict[str, object]]:
    """Etiquetas con la clave normalizada; si dos nombres coinciden gana el de más votos."""
    best: dict[str, ArtistTag] = {}
    for tag in tags:
        key = normalize_name(tag.name)
        if not _fits_index(key):
            continue
        if key not in best or tag.count > best[key].count:
            best[key] = tag
    return [
        {"artist_key": artist_key, "tag_key": key, "tag_name": tag.name, "weight": tag.count}
        for key, tag in sorted(best.items())
    ]


def demanded_tag_rows(rows: Sequence[dict[str, object]]) -> list[dict[str, object]]:
    """Las etiquetas de más peso (empate por clave) que se dejan pendientes en `graph_tag`."""
    ranked = sorted(rows, key=lambda row: (-int(row["weight"]), str(row["tag_key"])))  # type: ignore[call-overload]
    return [
        {"tag_key": row["tag_key"], "tag_name": row["tag_name"], "version": NORMALIZER_VERSION}
        for row in ranked[:DEMANDED_TAGS_PER_ARTIST]
    ]


def duration_row(artist_key: str, title_key: str, length_ms: int, source: str) -> dict[str, object]:
    return {
        "artist_key": artist_key,
        "title_key": title_key,
        "version": NORMALIZER_VERSION,
        "duration_s": max(1, round(length_ms / 1000)),
        "source": source,
        "ttl_seconds": DURATION_TTL.total_seconds(),
    }


def tag_track_rows(
    recordings: Sequence[RecordingMetadata],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Filas de `graph_tag_track` y de duración (sólo si traen `length_ms`), en el orden recibido.

    Una grabación sin artista o sin clave que quepa se descarta; si dos normalizan a la misma clave gana la primera.
    """
    tracks: list[dict[str, object]] = []
    durations: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for recording in recordings:
        if recording.artist_name is None:
            continue
        artist_key, title_key = normalize_name(recording.artist_name), normalize_title(recording.title)
        if not _fits_index(artist_key) or not _fits_index(title_key) or (artist_key, title_key) in seen:
            continue
        seen.add((artist_key, title_key))
        tracks.append(
            {
                "artist_key": artist_key,
                "title_key": title_key,
                "artist_name": recording.artist_name,
                "title": recording.title,
                "rank": len(tracks) + 1,
                "external_id": recording.recording_mbid,
            }
        )
        if recording.length_ms is not None:
            durations.append(duration_row(artist_key, title_key, recording.length_ms, SOURCE_RECORDING_METADATA))
    return tracks, durations


def top_track_rows(
    artist_key: str, recordings: Sequence[TopRecording]
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Filas de `graph_artist_top_track` y de duración (sólo si la grabación trae `length_ms`).

    Si dos títulos normalizan a la misma clave se queda el de menor `rank`.
    """
    best: dict[str, TopRecording] = {}
    for recording in recordings:
        key = normalize_title(recording.title)
        if not _fits_index(key):
            continue
        if key not in best or recording.rank < best[key].rank:
            best[key] = recording
    tracks: list[dict[str, object]] = []
    durations: list[dict[str, object]] = []
    for key, recording in best.items():
        tracks.append(
            {
                "artist_key": artist_key,
                "title_key": key,
                "title": recording.title,
                "rank": recording.rank,
                "external_id": recording.recording_mbid,
            }
        )
        if recording.length_ms is not None:
            durations.append(
                {
                    "artist_key": artist_key,
                    "title_key": key,
                    "version": NORMALIZER_VERSION,
                    "duration_s": max(1, round(recording.length_ms / 1000)),
                    "source": SOURCE_TOP_RECORDINGS,
                    "ttl_seconds": DURATION_TTL.total_seconds(),
                }
            )
    return tracks, durations


ClaimableColumn = Literal["similar", "tags", "top_tracks"]
_CLAIMABLE_COLUMNS = ("similar", "tags", "top_tracks")


def claimable_row_sql(column: ClaimableColumn, alias: str | None = None, *, lease_grace: timedelta | None = None) -> str:
    """Condición SQL de que el lector puede reclamar ahora la fila de `column` (sin mirar la demanda).

    Es la única definición: la usan el reclamo y quien necesita saber si aún puede llegar una respuesta.
    `alias` es el de `graph_artist` en la consulta que la incluye. Con `lease_grace`, un arrendamiento que vence
    dentro de ese plazo también cuenta: la fila está en vuelo y su respuesta llegará, o se reclamará de nuevo, pronto.
    """
    if column not in _CLAIMABLE_COLUMNS:
        raise ValueError(f"columna no reclamable: {column!r}")
    prefix = f"{alias}." if alias else ""
    lease_limit = "now()" if lease_grace is None else f"now() + interval '{int(lease_grace.total_seconds())} seconds'"
    return (
        f"{prefix}provider = 'listenbrainz' AND {prefix}external_id IS NOT NULL "
        f"AND ({prefix}{column}_next_due_at IS NULL OR {prefix}{column}_next_due_at <= now()) "
        f"AND ({prefix}{column}_claimed_until IS NULL OR {prefix}{column}_claimed_until <= {lease_limit}) "
    )


# Reclamo de una fila: se escribe sólo su arrendamiento (`*_claimed_until`) y se devuelve. El plazo de refresco
# (`*_next_due_at`) decide la caducidad de lo leído y sólo lo escribe quien guarda un resultado. Si el proceso cae o
# la petición falla sin escribir, la fila vuelve a estar pendiente cuando vence el arrendamiento.
_CLAIM_SQL = {
    kind: text(
        "WITH picked AS ("
        "SELECT artist_key, external_id FROM graph_artist "
        f"WHERE {claimable_row_sql(column)}"
        "AND last_used_at >= now() - make_interval(secs => :demand_seconds) "
        f"ORDER BY {column}_next_due_at NULLS FIRST, last_used_at DESC, artist_key "
        "LIMIT 1 FOR UPDATE SKIP LOCKED) "
        f"UPDATE graph_artist g SET {column}_claimed_until = now() + make_interval(secs => :lease_seconds) "
        "FROM picked WHERE g.provider = 'listenbrainz' AND g.artist_key = picked.artist_key "
        "RETURNING g.artist_key, picked.external_id"
    )
    for kind, column in ((SIMILAR, "similar"), (TAGS, "tags"), (TOP_TRACKS, "top_tracks"))
}
_DEFER_SQL = {
    kind: text(
        f"UPDATE graph_artist SET {column}_claimed_until = now() + make_interval(secs => :lease_seconds) "
        "WHERE provider = 'listenbrainz' AND artist_key = :artist_key AND external_id = :mbid"
    )
    for kind, column in ((SIMILAR, "similar"), (TAGS, "tags"), (TOP_TRACKS, "top_tracks"))
}
_DEFER_TAG_SQL = text(
    "UPDATE graph_tag SET claimed_until = now() + make_interval(secs => :lease_seconds) "
    "WHERE provider = 'listenbrainz' AND tag_key = :tag_key"
)
_SELECT_PREVIOUS_STATUS = {
    kind: text(
        f"SELECT {column}_status FROM graph_artist WHERE provider = 'listenbrainz' "
        "AND artist_key = :artist_key AND external_id = :mbid FOR UPDATE"
    )
    for kind, column in ((SIMILAR, "similar"), (TAGS, "tags"), (TOP_TRACKS, "top_tracks"))
}
_UPDATE_STATUS = {
    kind: text(
        f"UPDATE graph_artist SET {column}_status = :status, {column}_next_due_at = :next_due_at, "
        f"{column}_claimed_until = NULL, normalizer_version = :version WHERE provider = 'listenbrainz' AND artist_key = :artist_key"
    )
    for kind, column in ((SIMILAR, "similar"), (TAGS, "tags"), (TOP_TRACKS, "top_tracks"))
}
_DELETE_SIMILAR = text(
    "DELETE FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key = :artist_key"
)
_INSERT_SIMILAR = text(
    "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match, similar_external_id) "
    "VALUES ('listenbrainz', :artist_key, :similar_key, :similar_name, :match, :similar_external_id)"
)
_DELETE_TAGS = text("DELETE FROM graph_artist_tag WHERE provider = 'listenbrainz' AND artist_key = :artist_key")
_INSERT_TAG = text(
    "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
    "VALUES ('listenbrainz', :artist_key, :tag_key, :tag_name, :weight)"
)
_DELETE_TOP_TRACKS = text(
    "DELETE FROM graph_artist_top_track WHERE provider = 'listenbrainz' AND artist_key = :artist_key"
)
_INSERT_TOP_TRACK = text(
    "INSERT INTO graph_artist_top_track (provider, artist_key, title_key, title, rank, external_id) "
    "VALUES ('listenbrainz', :artist_key, :title_key, :title, :rank, :external_id)"
)
# Sin tocar lo que ya hay: una etiqueta ya leída no vuelve a quedar pendiente por salir en otro artista.
_INSERT_PENDING_TAG = text(
    "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version) "
    "VALUES ('listenbrainz', :tag_key, :tag_name, :version) "
    "ON CONFLICT (provider, tag_key) DO NOTHING"
)
_CLAIM_TAG_SQL = text(
    "WITH picked AS ("
    "SELECT tag_key, tag_name FROM graph_tag "
    "WHERE provider = 'listenbrainz' AND (next_due_at IS NULL OR next_due_at <= now()) "
    "AND (claimed_until IS NULL OR claimed_until <= now()) "
    "ORDER BY next_due_at NULLS FIRST, tag_key LIMIT 1 FOR UPDATE SKIP LOCKED) "
    "UPDATE graph_tag g SET claimed_until = now() + make_interval(secs => :lease_seconds) "
    "FROM picked WHERE g.provider = 'listenbrainz' AND g.tag_key = picked.tag_key "
    "RETURNING g.tag_key, picked.tag_name"
)
_SELECT_PREVIOUS_TAG_STATUS = text(
    "SELECT status FROM graph_tag WHERE provider = 'listenbrainz' AND tag_key = :tag_key FOR UPDATE"
)
_UPDATE_TAG_STATUS = text(
    "UPDATE graph_tag SET status = :status, next_due_at = :next_due_at, claimed_until = NULL, "
    "normalizer_version = :version "
    "WHERE provider = 'listenbrainz' AND tag_key = :tag_key"
)
_DELETE_TAG_TRACKS = text("DELETE FROM graph_tag_track WHERE provider = 'listenbrainz' AND tag_key = :tag_key")
_INSERT_TAG_TRACK = text(
    "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank, external_id) "
    "VALUES ('listenbrainz', :tag_key, :artist_key, :title_key, :artist_name, :title, :rank, :external_id) "
    "ON CONFLICT (provider, tag_key, artist_key, title_key) DO NOTHING"
)
_UPSERT_DURATION = text(
    "INSERT INTO graph_track_duration "
    "(provider, artist_key, title_key, normalizer_version, duration_s, source, checked_at, expires_at) "
    "VALUES ('listenbrainz', :artist_key, :title_key, :version, :duration_s, :source, now(), "
    "now() + make_interval(secs => CAST(:ttl_seconds AS double precision))) "
    "ON CONFLICT (provider, artist_key, title_key) DO UPDATE SET "
    "normalizer_version = EXCLUDED.normalizer_version, duration_s = EXCLUDED.duration_s, "
    "source = EXCLUDED.source, checked_at = EXCLUDED.checked_at, expires_at = EXCLUDED.expires_at"
)


class PostgresListenBrainzGraphStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim(self, kind: str, *, lease: timedelta) -> ClaimedArtist | None:
        """Reclama una fila pendiente o vencida de ese tipo, o `None` si no hay."""
        async with self._engine.begin() as connection:
            row = (
                await connection.execute(
                    _CLAIM_SQL[kind],
                    {"lease_seconds": lease.total_seconds(), "demand_seconds": LISTENBRAINZ_DEMAND_WINDOW.total_seconds()},
                )
            ).first()
        return None if row is None else ClaimedArtist(row[0], row[1])

    async def defer(self, kind: str, artist_key: str, *, mbid: str, lease: timedelta) -> None:
        """Alarga el arrendamiento de una fila reclamada sin tocar su plazo ni su estado.

        Si el MBID de la fila ya no es el reclamado, no toca nada: la fila se reinició y ya no es la misma lectura.
        """
        async with self._engine.begin() as connection:
            await connection.execute(
                _DEFER_SQL[kind], {"artist_key": artist_key, "mbid": mbid, "lease_seconds": lease.total_seconds()}
            )

    async def defer_tag(self, tag_key: str, *, lease: timedelta) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_DEFER_TAG_SQL, {"tag_key": tag_key, "lease_seconds": lease.total_seconds()})

    async def record_similar(
        self,
        artist_key: str,
        status: str,
        artists: Sequence[SimilarArtist],
        *,
        mbid: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool:
        """Guarda los similares del artista, sin crear filas para sus vecinos.

        `False`: la fila ya no existe o su MBID ya no es el leído (se reinició mientras se leía); no se escribe nada.
        """
        similar = similar_rows(artist_key, artists)
        async with self._engine.begin() as connection:
            replaces = await self._update_status(
                connection, SIMILAR, artist_key, mbid, status, next_due_at, retry_due_at
            )
            if replaces is None:
                return False
            if replaces:
                await connection.execute(_DELETE_SIMILAR, {"artist_key": artist_key})
                if similar:
                    await connection.execute(_INSERT_SIMILAR, similar)
        return True

    async def record_tags(
        self,
        artist_key: str,
        status: str,
        tags: Sequence[ArtistTag],
        *,
        mbid: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool:
        rows = tag_rows(artist_key, tags)
        async with self._engine.begin() as connection:
            replaces = await self._update_status(
                connection, TAGS, artist_key, mbid, status, next_due_at, retry_due_at
            )
            if replaces is None:
                return False
            if replaces:
                await connection.execute(_DELETE_TAGS, {"artist_key": artist_key})
                if rows:
                    await connection.execute(_INSERT_TAG, rows)
                    if status == STATUS_OK:
                        demanded = sorted(demanded_tag_rows(rows), key=lambda row: str(row["tag_key"]))
                        await connection.execute(_INSERT_PENDING_TAG, demanded)
        return True

    async def claim_tag(self, *, lease: timedelta) -> ClaimedTag | None:
        """Reclama una etiqueta pendiente o vencida, o `None` si no hay."""
        async with self._engine.begin() as connection:
            row = (await connection.execute(_CLAIM_TAG_SQL, {"lease_seconds": lease.total_seconds()})).first()
        return None if row is None else ClaimedTag(row[0], row[1])

    async def record_tag_tracks(
        self,
        tag_key: str,
        status: str,
        recordings: Sequence[RecordingMetadata],
        extra_durations: Sequence[dict[str, object]],
        *,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool:
        """Guarda las grabaciones de la etiqueta y sus duraciones. `False`: la fila ya no existe.

        Las duraciones se escriben aunque la lista previa se conserve: son datos válidos.
        """
        tracks, durations = tag_track_rows(recordings)
        async with self._engine.begin() as connection:
            previous = (
                await connection.execute(_SELECT_PREVIOUS_TAG_STATUS, {"tag_key": tag_key})
            ).first()
            if previous is None:
                return False
            replaces = replaces_rows(status, previous[0])
            await connection.execute(
                _UPDATE_TAG_STATUS,
                {
                    "tag_key": tag_key,
                    "status": status,
                    "next_due_at": next_due_at if replaces else retry_due_at,
                    "version": NORMALIZER_VERSION,
                },
            )
            if replaces:
                await connection.execute(_DELETE_TAG_TRACKS, {"tag_key": tag_key})
                if tracks:
                    ordered_tracks = sorted(tracks, key=lambda row: (str(row["artist_key"]), str(row["title_key"])))
                    await connection.execute(_INSERT_TAG_TRACK, [{"tag_key": tag_key, **track} for track in ordered_tracks])
            all_durations = _by_key([*durations, *extra_durations])
            if all_durations:
                await connection.execute(_UPSERT_DURATION, all_durations)
        return True

    async def record_top_tracks(
        self,
        artist_key: str,
        status: str,
        recordings: Sequence[TopRecording],
        *,
        mbid: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool:
        tracks, durations = top_track_rows(artist_key, recordings)
        async with self._engine.begin() as connection:
            replaces = await self._update_status(
                connection, TOP_TRACKS, artist_key, mbid, status, next_due_at, retry_due_at
            )
            if replaces is None:
                return False
            if replaces:
                await connection.execute(_DELETE_TOP_TRACKS, {"artist_key": artist_key})
                if tracks:
                    await connection.execute(_INSERT_TOP_TRACK, sorted(tracks, key=lambda row: str(row["title_key"])))
                if durations:
                    await connection.execute(_UPSERT_DURATION, _by_key(durations))
        return True

    @staticmethod
    async def _update_status(
        connection: AsyncConnection,
        kind: str,
        artist_key: str,
        mbid: str,
        status: str,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool | None:
        """Fija estado y plazo con la fila bloqueada.

        `None`: no hay fila o su MBID ya no es el leído; si no, si debe sustituir las hijas.
        """
        found = (
            await connection.execute(_SELECT_PREVIOUS_STATUS[kind], {"artist_key": artist_key, "mbid": mbid})
        ).first()
        if found is None:
            return None
        replaces = replaces_rows(status, found[0])
        await connection.execute(
            _UPDATE_STATUS[kind],
            {
                "artist_key": artist_key,
                "status": status,
                "next_due_at": next_due_at if replaces else retry_due_at,
                "version": NORMALIZER_VERSION,
            },
        )
        return replaces
