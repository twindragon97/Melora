"""Importar un álbum del proveedor al catálogo compartido (D-257, saved-album-import.md §1.2-1.3).

Dos mitades, como `search_result_materialization.py`:

- `plan_album_import` es **pura**: sin red ni base de datos. Decide qué posiciones
  se escriben y rechaza lo que no se puede importar.
- `write_album_import` escribe sobre la conexión del llamante: sin `COMMIT`, sin
  E/S de red. El tope diario, el cerrojo consultivo y la auditoría son de quien
  la llama (S3).

El llamante pasa el álbum ya leído (con la sustitución OMV por ATV hecha por
`fetch_album`) y la bandera `audio_versions_resolved` como parámetros simples:
`catalog/` no importa de `interfaces/`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.store import resolve_live_track_id
from melora.catalog.artist_identity import resolve_artist_for_insert
from melora.catalog.materialization import MAX_DURATION_SECONDS, MAX_TEXT_LENGTH
from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.catalog.search_result_materialization import (
    _FILL_TRACK_ARTWORK_SQL,
    _INSERT_RECORDING_SQL,
    _INSERT_TRACK_ARTIST_SQL,
    _INSERT_TRACK_SQL,
    _MANUAL_CONFIDENCE,
    _PRIMARY_POSITION,
    _PRIMARY_ROLE,
    _SELECT_RECORDING_SQL,
)
from melora.catalog.variant import VariantDescriptor, variant_key
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, AlbumDetail, ArtistRef

#: Más posiciones que esto no se importan (spec §1.3): 422 `library.album_not_importable`.
MAX_ALBUM_POSITIONS = 200

PROVIDER = "youtube_music"

_MIN_RELEASE_YEAR = 1000
_MAX_RELEASE_YEAR = 9999
_DISC_NO = 1
_DEFAULT_VERSION_TYPE = "original"
_UNKNOWN_EXPLICITNESS = "unknown"
_ALBUM_RELEASE_TYPE = "album"
_ALBUM_EDITION = "standard"

_INSERT_ALBUM_SQL = text(
    "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_type, "
    "edition, total_tracks, release_year, normalizer_version, created_at, artwork_id) "
    "VALUES (:id, :title, :title_normalized, :primary_artist_id, :release_type, :edition, "
    ":total_tracks, :release_year, :normalizer_version, now(), :artwork_id)"
)
_INSERT_PROVIDER_REF_SQL = text(
    "INSERT INTO album_provider_ref (provider, external_id, album_id, fetched_at) "
    "VALUES (:provider, :external_id, :album_id, now()) "
    "ON CONFLICT (provider, external_id) DO NOTHING RETURNING album_id"
)
_INSERT_UNREAD_PROVIDER_REF_SQL = text(
    "INSERT INTO album_provider_ref (provider, external_id, album_id, fetched_at) "
    "VALUES (:provider, :external_id, :album_id, NULL) "
    "ON CONFLICT (provider, external_id) DO NOTHING RETURNING album_id"
)
_SELECT_PROVIDER_REF_SQL = text(
    "SELECT album_id FROM album_provider_ref WHERE provider = :provider AND external_id = :external_id"
)
_INSERT_ALBUM_TRACK_SQL = text(
    "INSERT INTO album_track (album_id, track_id, disc_no, track_no, provider_video_id) "
    "VALUES (:album_id, :track_id, :disc_no, :track_no, :provider_video_id)"
)
_UPDATE_TOTAL_TRACKS_SQL = text("UPDATE album SET total_tracks = :total_tracks WHERE id = :album_id")


class AlbumImportRejected(Exception):
    """Base de los rechazos del plan: no se escribe nada."""


class AlbumNotImportableError(AlbumImportRejected):
    """Sin posiciones importables, sin artista o título de álbum, o por encima del tope (S3: 422)."""


class AlbumProviderUnavailableError(AlbumImportRejected):
    """La sustitución OMV por ATV falló y hay OMV: se guardarían como OMV pistas con ATV (S3: 503)."""


@dataclass(frozen=True, slots=True)
class PlannedArtist:
    name: str
    name_normalized: str
    youtube_music_id: str | None


@dataclass(frozen=True, slots=True)
class PlannedPosition:
    #: Posición (1..n) en el orden del proveedor; las omitidas dejan hueco.
    track_no: int
    #: ATV, o el videoclip cuando no hay ATV. Va a `album_track.provider_video_id`.
    video_id: str
    title: str
    title_normalized: str
    duration_ms: int
    is_official_audio: bool
    artist: PlannedArtist


@dataclass(frozen=True, slots=True)
class AlbumImportPlan:
    browse_id: str
    title: str
    title_normalized: str
    release_year: int | None
    album_artist: PlannedArtist
    positions: tuple[PlannedPosition, ...]


@dataclass(frozen=True, slots=True)
class AlbumImportResult:
    album_id: uuid.UUID
    #: `False` si otra importación del mismo `browse_id` ganó la carrera.
    created: bool
    tracks_created: int
    tracks_reused: int


@dataclass(frozen=True, slots=True)
class AlbumMetadata:
    """Los metadatos del álbum, validados igual que en `plan_album_import`."""

    title: str
    title_normalized: str
    release_year: int | None
    album_artist: PlannedArtist


def album_metadata(album: AlbumDetail) -> AlbumMetadata:
    """Valida y normaliza los metadatos del álbum, sin mirar las posiciones.

    Es la primera mitad de `plan_album_import` y la usa también el refresco cuando
    la sustitución OMV falló: se aplican sólo los metadatos (§3.3, R3).
    """
    if len(album.tracks) > MAX_ALBUM_POSITIONS:
        raise AlbumNotImportableError("El álbum tiene demasiadas posiciones.")
    title = _clean(album.title)
    album_artist = _artist(album.artists[0] if album.artists else None)
    if title is None or album_artist is None:
        raise AlbumNotImportableError("El álbum no tiene título o artista.")
    year = album.year
    return AlbumMetadata(
        title=title,
        title_normalized=normalize_title(title),
        release_year=year if year is not None and _MIN_RELEASE_YEAR <= year <= _MAX_RELEASE_YEAR else None,
        album_artist=album_artist,
    )


def plan_album_import(album: AlbumDetail, *, audio_versions_resolved: bool) -> AlbumImportPlan:
    metadata = album_metadata(album)
    positions = _importable_positions(album, metadata.album_artist)
    if not audio_versions_resolved and any(not p.is_official_audio for p in positions):
        raise AlbumProviderUnavailableError("No se pudo sustituir el videoclip por su audio.")
    if not positions:
        raise AlbumNotImportableError("El álbum no tiene ninguna posición importable.")

    return AlbumImportPlan(
        browse_id=album.browse_id,
        title=metadata.title,
        title_normalized=metadata.title_normalized,
        release_year=metadata.release_year,
        album_artist=metadata.album_artist,
        positions=positions,
    )


def _importable_positions(
    album: AlbumDetail, album_artist: PlannedArtist
) -> tuple[PlannedPosition, ...]:
    positions: list[PlannedPosition] = []
    seen_video_ids: set[str] = set()
    for track_no, track in enumerate(album.tracks, start=1):
        track_title = _clean(track.title)
        duration = track.duration_s
        if (
            not track.video_id
            or track.video_id in seen_video_ids
            or track_title is None
            or duration is None
            or not 0 < duration <= MAX_DURATION_SECONDS
        ):
            continue
        seen_video_ids.add(track.video_id)
        positions.append(
            PlannedPosition(
                track_no=track_no,
                video_id=track.video_id,
                title=track_title,
                title_normalized=normalize_title(track_title),
                duration_ms=duration * 1000,
                is_official_audio=track.video_type == OFFICIAL_AUDIO_VIDEO_TYPE,
                # Sin crédito propio, la pista hereda al artista del álbum.
                artist=_artist(track.artists[0] if track.artists else None) or album_artist,
            )
        )
    return tuple(positions)


def _artist(ref: ArtistRef | None) -> PlannedArtist | None:
    if ref is None:
        return None
    name = _clean(ref.name)
    if name is None:
        return None
    return PlannedArtist(
        name=name,
        name_normalized=normalize_name(name),
        youtube_music_id=ref.provider_id,
    )


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()[:MAX_TEXT_LENGTH].strip()
    return stripped or None


class _LostTheRecordingRace(Exception):
    """Otra petición ganó `track_recording`: se deshace la pista propia en su SAVEPOINT."""


class _LostTheAlbumRace(Exception):
    """Otra importación del mismo `browse_id` ganó `album_provider_ref`: se deshace todo."""


async def write_album_import(
    connection: AsyncConnection,
    plan: AlbumImportPlan,
    *,
    artwork_id: uuid.UUID | None,
) -> AlbumImportResult:
    """Escribe el álbum del plan sobre la conexión del llamante (ya dentro de su transacción).

    Todo va dentro de un SAVEPOINT: si otra importación del mismo `browse_id`
    ganó, se deshace entero y se devuelve el álbum ganador.
    """
    try:
        async with connection.begin_nested():
            return await _write(connection, plan, artwork_id)
    except _LostTheAlbumRace:
        return await _race_winner(connection, plan.browse_id)


async def write_minimal_album_copy(
    connection: AsyncConnection,
    *,
    browse_id: str,
    title: str,
    artist_name: str | None,
    artwork_id: uuid.UUID | None,
) -> AlbumImportResult:
    """Copia mínima de un álbum que el proveedor ya no da (conversión D-257.7, §6).

    Título, artista **nuevo por nombre** (sin id de proveedor `resolve_artist_for_insert`
    nunca une, D-206), carátula, `album_provider_ref` con `fetched_at` NULL y ninguna
    `album_track`: la lista se completa si el proveedor vuelve a dar el álbum.
    Mismas reglas de transacción y de carrera que `write_album_import`.
    """
    clean_title = _clean(title)
    clean_artist = _clean(artist_name)
    if clean_title is None or clean_artist is None:
        raise AlbumNotImportableError("La fila antigua no tiene título o artista.")
    try:
        async with connection.begin_nested():
            artist_id = await resolve_artist_for_insert(
                connection,
                youtube_music_id=None,
                artist_name=clean_artist,
                artist_name_normalized=normalize_name(clean_artist),
                normalizer_version=NORMALIZER_VERSION,
            )
            album_id = uuid.uuid4()
            await connection.execute(
                _INSERT_ALBUM_SQL,
                {
                    "id": album_id,
                    "title": clean_title,
                    "title_normalized": normalize_title(clean_title),
                    "primary_artist_id": artist_id,
                    "release_type": _ALBUM_RELEASE_TYPE,
                    "edition": _ALBUM_EDITION,
                    "total_tracks": None,
                    "release_year": None,
                    "normalizer_version": NORMALIZER_VERSION,
                    "artwork_id": artwork_id,
                },
            )
            claimed = await connection.scalar(
                _INSERT_UNREAD_PROVIDER_REF_SQL,
                {"provider": PROVIDER, "external_id": browse_id, "album_id": album_id},
            )
            if claimed is None:
                raise _LostTheAlbumRace
    except _LostTheAlbumRace:
        return await _race_winner(connection, browse_id)
    return AlbumImportResult(album_id=album_id, created=True, tracks_created=0, tracks_reused=0)


async def _race_winner(connection: AsyncConnection, browse_id: str) -> AlbumImportResult:
    winner = await connection.scalar(
        _SELECT_PROVIDER_REF_SQL, {"provider": PROVIDER, "external_id": browse_id}
    )
    if winner is None:
        # La aplicación no tiene DELETE sobre `album_provider_ref`: no debería ocurrir.
        raise DatabaseUnavailableError("El álbum que ganó la carrera no se encuentra al releerlo.")
    return AlbumImportResult(album_id=winner, created=False, tracks_created=0, tracks_reused=0)


async def _write(
    connection: AsyncConnection, plan: AlbumImportPlan, artwork_id: uuid.UUID | None
) -> AlbumImportResult:
    artist = plan.album_artist
    album_artist_id = await resolve_artist_for_insert(
        connection,
        youtube_music_id=artist.youtube_music_id,
        artist_name=artist.name,
        artist_name_normalized=artist.name_normalized,
        normalizer_version=NORMALIZER_VERSION,
    )
    album_id = uuid.uuid4()
    await connection.execute(
        _INSERT_ALBUM_SQL,
        {
            "id": album_id,
            "title": plan.title,
            "title_normalized": plan.title_normalized,
            "primary_artist_id": album_artist_id,
            "release_type": _ALBUM_RELEASE_TYPE,
            "edition": _ALBUM_EDITION,
            "total_tracks": len(plan.positions),
            "release_year": plan.release_year,
            "normalizer_version": NORMALIZER_VERSION,
            "artwork_id": artwork_id,
        },
    )
    claimed = await connection.scalar(
        _INSERT_PROVIDER_REF_SQL,
        {"provider": PROVIDER, "external_id": plan.browse_id, "album_id": album_id},
    )
    if claimed is None:
        raise _LostTheAlbumRace

    created = reused = 0
    track_ids_written: set[uuid.UUID] = set()
    for position in plan.positions:
        track_id, was_created = await _track_for_position(connection, position, artwork_id)
        # Dos video_id que llevan a la misma pista violarían la PK de `album_track`.
        if track_id in track_ids_written:
            continue
        track_ids_written.add(track_id)
        created += was_created
        reused += not was_created
        await connection.execute(
            _INSERT_ALBUM_TRACK_SQL,
            {
                "album_id": album_id,
                "track_id": track_id,
                "disc_no": _DISC_NO,
                "track_no": position.track_no,
                "provider_video_id": position.video_id,
            },
        )
    if len(track_ids_written) != len(plan.positions):
        await connection.execute(
            _UPDATE_TOTAL_TRACKS_SQL,
            {"total_tracks": len(track_ids_written), "album_id": album_id},
        )
    return AlbumImportResult(
        album_id=album_id, created=True, tracks_created=created, tracks_reused=reused
    )


async def _track_for_position(
    connection: AsyncConnection, position: PlannedPosition, artwork_id: uuid.UUID | None
) -> tuple[uuid.UUID, bool]:
    """La pista de la posición y si se creó. Una existente no se reescribe."""
    if not position.is_official_audio:
        return await _insert_track(connection, position, artwork_id=None, with_recording=False), True

    existing = await connection.scalar(_SELECT_RECORDING_SQL, {"video_id": position.video_id})
    if existing is None:
        try:
            async with connection.begin_nested():
                track_id = await _insert_track(
                    connection, position, artwork_id=artwork_id, with_recording=True
                )
            return track_id, True
        except _LostTheRecordingRace:
            existing = await connection.scalar(_SELECT_RECORDING_SQL, {"video_id": position.video_id})
            if existing is None:
                raise DatabaseUnavailableError(
                    "La grabación que ganó la carrera no se encuentra al releerla."
                ) from None
    track_id = await resolve_live_track_id(connection, existing)
    if artwork_id is not None:
        await connection.execute(
            _FILL_TRACK_ARTWORK_SQL, {"artwork_id": artwork_id, "track_id": track_id}
        )
    return track_id, False


async def _insert_track(
    connection: AsyncConnection,
    position: PlannedPosition,
    *,
    artwork_id: uuid.UUID | None,
    with_recording: bool,
) -> uuid.UUID:
    artist = position.artist
    artist_id = await resolve_artist_for_insert(
        connection,
        youtube_music_id=artist.youtube_music_id,
        artist_name=artist.name,
        artist_name_normalized=artist.name_normalized,
        normalizer_version=NORMALIZER_VERSION,
    )
    descriptor = VariantDescriptor(
        version_type=_DEFAULT_VERSION_TYPE,
        explicitness=_UNKNOWN_EXPLICITNESS,
        version_label="",
        remaster_year=None,
        is_official_audio=position.is_official_audio,
    )
    track_id = uuid.uuid4()
    await connection.execute(
        _INSERT_TRACK_SQL,
        {
            "id": track_id,
            "title": position.title,
            "title_normalized": position.title_normalized,
            "primary_artist_id": artist_id,
            "duration_ms": position.duration_ms,
            "version_type": descriptor.version_type,
            "explicitness": descriptor.explicitness,
            "version_label": descriptor.version_label,
            "remaster_year": descriptor.remaster_year,
            "is_official_audio": descriptor.is_official_audio,
            "variant_key": variant_key(descriptor),
            "normalizer_version": NORMALIZER_VERSION,
            "artwork_id": artwork_id,
        },
    )
    await connection.execute(
        _INSERT_TRACK_ARTIST_SQL,
        {
            "track_id": track_id,
            "artist_id": artist_id,
            "role": _PRIMARY_ROLE,
            "position": _PRIMARY_POSITION,
        },
    )
    if with_recording:
        inserted = await connection.scalar(
            _INSERT_RECORDING_SQL,
            {
                "id": uuid.uuid4(),
                "track_id": track_id,
                "video_id": position.video_id,
                "confidence": _MANUAL_CONFIDENCE,
            },
        )
        if inserted is None:
            raise _LostTheRecordingRace
    return track_id
