"""Las tres consultas de navegación de catálogo (M6 §7 paso 3, m6-catalog.md §4).

Async SQLAlchemy 2 sobre el motor de `melora_app`, mismo estilo que
`identity/permission_store.py`: una clase `CatalogStore` que recibe un
`AsyncEngine`, abre su propia conexión por llamada y traduce los fallos de
conexión a `DatabaseUnavailableError`. Devuelve dataclasses de dominio, nunca
filas ni diccionarios: quien llame (la capa HTTP, cuando exista) no debe
saber que hay SQL detrás.
"""

from __future__ import annotations

import base64
import binascii
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.artist_visibility import artist_visible_sql
from melora.catalog.availability import (
    PlayableAsset,
    TrackAvailability,
    load_playable_assets,
    load_track_availability,
)
from melora.platform.errors import DatabaseUnavailableError, MeloraError

#: ADR-0011 §3: límite por defecto y máximo de cualquier paginación por
#: cursor. Se aplica aquí, en el dominio, y no solo en el borde HTTP (que
#: todavía no existe en M6): un consumidor interno futuro -- la semilla, un
#: script de mantenimiento -- tiene la misma garantía que un cliente HTTP.
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# Separador de campo dentro del cursor decodificado. Un carácter de control
# (`\x1f`, "unit separator") en vez de un símbolo imprimible como `|`: no
# puede aparecer en un `name_normalized` real, y aunque apareciera el cursor
# sigue siendo opaco para el cliente (ADR-0011 §3) -- lo único que importa es
# que el propio servidor pueda deshacer la codificación sin ambigüedad.
_CURSOR_FIELD_SEPARATOR = "\x1f"

# Tope de la mitad `name_normalized` del cursor. Generoso frente a lo que el
# esquema admite de verdad en `artist.name`, porque el cursor no es el sitio
# donde se valida un nombre: solo acota lo que un cliente puede hacer que el
# servidor mande a la base.
_CURSOR_NAME_MAX_LENGTH = 1024


class InvalidCursorError(MeloraError):
    """Un `cursor` de paginación no se pudo decodificar (ADR-0011 §3).

    No hace falta que el cursor esté firmado -- no es una credencial -- pero
    sí que un valor corrupto o inventado a mano produzca un error de dominio
    claro en vez de una excepción de bajo nivel sin traducir o, peor, un
    escaneo completo silencioso que ignorara el cursor roto.
    """


class UnknownArtistError(MeloraError):
    """Se pidió un artista cuyo id no existe en el catálogo."""


class UnknownAlbumError(MeloraError):
    """Se pidió un álbum cuyo id no existe en el catálogo."""


def _clamp_limit(limit: int) -> int:
    """Aplica el tope de ADR-0011 §3 en el dominio, no solo en el borde HTTP.

    Un `limit` por encima de `MAX_LIMIT` se recorta, no se rechaza: es un
    pedido de más que el propio dominio sabe corregir sin ambigüedad, y
    convertirlo en error obligaría a cada llamador (semilla, futura ruta
    HTTP) a repetir la misma validación. Por debajo de 1 se sube a 1: un
    `LIMIT 0` no es "una página vacía legítima", es una paginación que nunca
    podría terminar de recorrerse.
    """
    return min(max(limit, 1), MAX_LIMIT)


def _encode_cursor(name_normalized: str, artist_id: UUID) -> str:
    payload = f"{name_normalized}{_CURSOR_FIELD_SEPARATOR}{artist_id}"
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        payload = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidCursorError("El cursor de paginación no es un base64url válido.") from exc

    name_normalized, separator_found, raw_id = payload.partition(_CURSOR_FIELD_SEPARATOR)
    if not separator_found:
        raise InvalidCursorError("El cursor de paginación no trae desempate de id.")

    # La mitad `name_normalized` venía sin acotar y sin filtrar, y es la única
    # parte del cursor que no tiene forma fija. Dos consecuencias concretas,
    # las dos de entrada del cliente:
    #
    # - un `\x00` no se puede comparar como `text` en PostgreSQL, así que el
    #   error habría subido como fallo de base de datos: o un `503` con
    #   `logger.error` clasificando entrada del cliente como avería del
    #   servidor, o un `500` sin manejar;
    # - una cadena arbitrariamente larga se manda a la base sin motivo.
    #
    # `name_normalized` sale de `normalize_v1`, que no puede producir
    # caracteres de control (colapsa todo `\s` en espacio) ni nada que se
    # parezca a esto, así que rechazarlo no descarta ningún cursor legítimo.
    if len(name_normalized) > _CURSOR_NAME_MAX_LENGTH:
        raise InvalidCursorError(
            "El cursor de paginación trae una clave de orden demasiado larga."
        )
    if any(character < " " or character == "\x7f" for character in name_normalized):
        raise InvalidCursorError(
            "El cursor de paginación trae caracteres de control en la clave de orden."
        )
    try:
        artist_id = UUID(raw_id)
    except ValueError as exc:
        raise InvalidCursorError("El cursor de paginación trae un id que no es un UUID.") from exc

    return name_normalized, artist_id


@dataclass(frozen=True, slots=True)
class ArtistSummary:
    """Una fila de `GET /api/v1/artists` (M6 §4)."""

    id: UUID
    name: str
    disambiguation: str | None


@dataclass(frozen=True, slots=True)
class ArtistPage:
    items: tuple[ArtistSummary, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class AlbumSummary:
    """Una entrada de la discografía dentro de `GET /api/v1/artists/{id}`."""

    id: UUID
    title: str
    release_date: date | None
    release_type: str
    edition: str
    total_tracks: int | None


@dataclass(frozen=True, slots=True)
class ArtistDetail:
    id: UUID
    name: str
    disambiguation: str | None
    albums: tuple[AlbumSummary, ...]


@dataclass(frozen=True, slots=True)
class VariantFields:
    """Los campos de `VariantDescriptor` (ADR-0001 §3) ya persistidos en `track`."""

    version_type: str
    explicitness: str
    version_label: str
    remaster_year: int | None
    is_official_audio: bool


@dataclass(frozen=True, slots=True)
class TrackArtistRef:
    artist_id: UUID
    name: str
    role: str
    position: int


@dataclass(frozen=True, slots=True)
class AlbumTrack:
    """Una fila de `GET /api/v1/albums/{id}`: pista + variante + disponibilidad."""

    id: UUID
    title: str
    disc_no: int
    track_no: int
    duration_ms: int
    variant: VariantFields
    variant_key: str
    availability: TrackAvailability
    #: Asset compartido al que apunta `audio` de la fila, con su duración
    #: medida (ADR-0011 §7.1, D-126); `None` si no hay asset reproducible.
    playable_asset: PlayableAsset | None
    artists: tuple[TrackArtistRef, ...]


@dataclass(frozen=True, slots=True)
class AlbumDetail:
    id: UUID
    title: str
    primary_artist_id: UUID
    primary_artist_name: str
    release_date: date | None
    release_type: str
    edition: str
    total_tracks: int | None
    tracks: tuple[AlbumTrack, ...]


_LIST_ARTISTS_FIRST_PAGE_SQL = text(
    "SELECT id, name, name_normalized, disambiguation FROM artist a "
    f"WHERE {artist_visible_sql('a')} "
    "ORDER BY name_normalized ASC, id ASC LIMIT :fetch_limit"
)
# Comparación de valor de fila: `(name_normalized, id) > (:cursor_name,
# :cursor_id)` expresa "estrictamente después del cursor" en una sola
# condición, coherente con el orden `ORDER BY name_normalized, id` y con el
# índice `ix_artist_name_normalized_id` de la migración `0006`.
_LIST_ARTISTS_AFTER_CURSOR_SQL = text(
    "SELECT id, name, name_normalized, disambiguation FROM artist a "
    "WHERE (name_normalized, id) > (:cursor_name, :cursor_id) "
    f"AND {artist_visible_sql('a')} "
    "ORDER BY name_normalized ASC, id ASC LIMIT :fetch_limit"
)

# Un artista oculto responde igual que uno inexistente (404); ver
# `catalog/artist_visibility.py`.
_SELECT_ARTIST_SQL = text(
    "SELECT id, name, disambiguation FROM artist a "
    f"WHERE id = :artist_id AND {artist_visible_sql('a')}"
)
_SELECT_ALBUMS_BY_ARTIST_SQL = text(
    "SELECT id, title, release_date, release_type, edition, total_tracks "
    "FROM album WHERE primary_artist_id = :artist_id "
    "ORDER BY release_date ASC NULLS LAST, title_normalized ASC, id ASC"
)

# Guardar un álbum (`PUT /me/library/albums`) reutiliza esta misma condición de
# existencia vía `load_albums_with_primary_artist` (M10 Q4): si este `SELECT`
# gana un filtro, ese también.
#
# Se une con `artist` para traer el **nombre** del artista principal, no solo
# su id. La cabecera del álbum lo muestra ("AC/DC · 1980 · 10 songs"), y sin
# este join el cliente tendría que deducirlo rebuscando en los artistas de las
# pistas -- que falla justo en el caso de un álbum sin pistas, y deja la
# cabecera con el nombre en blanco.
_SELECT_ALBUM_SQL = text(
    "SELECT al.id, al.title, al.primary_artist_id, ar.name AS primary_artist_name, "
    "al.release_date, al.release_type, al.edition, al.total_tracks "
    "FROM album al JOIN artist ar ON ar.id = al.primary_artist_id "
    "WHERE al.id = :album_id"
)
_SELECT_ALBUM_TRACKS_SQL = text(
    "SELECT at.disc_no, at.track_no, t.id, t.title, t.duration_ms_canonical, "
    "t.version_type, t.explicitness, t.version_label, t.remaster_year, "
    "t.is_official_audio, t.variant_key "
    "FROM album_track at "
    "JOIN track t ON t.id = at.track_id "
    "WHERE at.album_id = :album_id "
    "ORDER BY at.disc_no ASC, at.track_no ASC"
)
_SELECT_TRACK_ARTISTS_SQL = text(
    "SELECT ta.track_id, ta.artist_id, ar.name, ta.role, ta.position "
    "FROM track_artist ta "
    "JOIN artist ar ON ar.id = ta.artist_id "
    "WHERE ta.track_id IN :track_ids "
    "ORDER BY ta.track_id ASC, ta.position ASC"
).bindparams(bindparam("track_ids", expanding=True))


@dataclass(frozen=True, slots=True)
class AlbumWithPrimaryArtist:
    """Un álbum con el nombre de su artista principal (subtítulo de una tarjeta)."""

    album: AlbumSummary
    artist_id: UUID
    artist_name: str


_SELECT_ALBUMS_WITH_ARTIST_SQL = text(
    "SELECT al.id, al.title, al.release_date, al.release_type, al.edition, "
    "al.total_tracks, ar.id AS artist_id, ar.name AS artist_name "
    "FROM album al JOIN artist ar ON ar.id = al.primary_artist_id "
    "WHERE al.id IN :ids"
).bindparams(bindparam("ids", expanding=True))

# Misma regla que `GET /artists/{id}`: un artista oculto no se distingue de uno
# inexistente.
_SELECT_VISIBLE_ARTISTS_SQL = text(
    "SELECT id, name, disambiguation FROM artist a "
    f"WHERE id IN :ids AND {artist_visible_sql('a')}"
).bindparams(bindparam("ids", expanding=True))


_SELECT_ARTISTS_SQL = text(
    "SELECT id, name, disambiguation FROM artist WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))


async def load_albums_with_primary_artist(
    connection: AsyncConnection, album_ids: Sequence[UUID]
) -> dict[UUID, AlbumWithPrimaryArtist]:
    """Los álbumes que existen entre `album_ids`, por id.

    Es también la comprobación de existencia de `PUT /me/library/albums`
    (M10 §2.2.3, Q4): guardar un álbum exige exactamente lo que exige abrir su
    página (`_SELECT_ALBUM_SQL`), que hoy es solo que exista. Si
    `GET /albums/{id}` gana un filtro de visibilidad, este cambio debe llegar
    aquí también, o se podrá guardar lo que ya no se puede ver.
    """
    if not album_ids:
        return {}
    rows = (
        await connection.execute(_SELECT_ALBUMS_WITH_ARTIST_SQL, {"ids": list(album_ids)})
    ).mappings().all()
    return {
        row["id"]: AlbumWithPrimaryArtist(
            album=AlbumSummary(
                id=row["id"],
                title=row["title"],
                release_date=row["release_date"],
                release_type=row["release_type"],
                edition=row["edition"],
                total_tracks=row["total_tracks"],
            ),
            artist_id=row["artist_id"],
            artist_name=row["artist_name"],
        )
        for row in rows
    }


async def load_artist_summaries(
    connection: AsyncConnection, artist_ids: Sequence[UUID]
) -> dict[UUID, ArtistSummary]:
    """Los artistas de `artist_ids` que existen, **sin** filtro de visibilidad.

    Para lo que ya es del usuario: un artista seguido sigue en su lista aunque
    haya dejado de verse (M10 §2.2.2). Para decidir si algo se puede *mostrar*
    o *seguir* se usa `load_visible_artist_summaries`.
    """
    if not artist_ids:
        return {}
    rows = (await connection.execute(_SELECT_ARTISTS_SQL, {"ids": list(artist_ids)})).mappings().all()
    return {
        row["id"]: ArtistSummary(
            id=row["id"], name=row["name"], disambiguation=row["disambiguation"]
        )
        for row in rows
    }


async def load_visible_artist_summaries(
    connection: AsyncConnection, artist_ids: Sequence[UUID]
) -> dict[UUID, ArtistSummary]:
    """Solo los artistas de `artist_ids` que son visibles (`artist_visible_sql`)."""
    if not artist_ids:
        return {}
    rows = (
        await connection.execute(_SELECT_VISIBLE_ARTISTS_SQL, {"ids": list(artist_ids)})
    ).mappings().all()
    return {
        row["id"]: ArtistSummary(
            id=row["id"], name=row["name"], disambiguation=row["disambiguation"]
        )
        for row in rows
    }


class CatalogStore:
    """Lecturas de catálogo compartido, sin ningún estado privado de usuario."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_artists(
        self, *, limit: int = DEFAULT_LIMIT, cursor: str | None = None
    ) -> ArtistPage:
        """`GET /api/v1/artists`: orden `(name_normalized, id)`, cursor opaco."""
        effective_limit = _clamp_limit(limit)
        params: dict[str, object] = {"fetch_limit": effective_limit + 1}
        sql = _LIST_ARTISTS_FIRST_PAGE_SQL
        if cursor is not None:
            cursor_name, cursor_id = _decode_cursor(cursor)
            params["cursor_name"] = cursor_name
            params["cursor_id"] = cursor_id
            sql = _LIST_ARTISTS_AFTER_CURSOR_SQL

        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(sql, params)).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la lista de artistas: la base de datos no respondió."
            ) from exc

        # Se piden `effective_limit + 1` filas para saber si hay página
        # siguiente sin una segunda consulta `COUNT`: si sobra una fila, esa
        # fila de más nunca se devuelve, solo aporta la clave del cursor.
        has_more = len(rows) > effective_limit
        page_rows = rows[:effective_limit]

        items = tuple(
            ArtistSummary(id=row["id"], name=row["name"], disambiguation=row["disambiguation"])
            for row in page_rows
        )
        next_cursor = (
            _encode_cursor(page_rows[-1]["name_normalized"], page_rows[-1]["id"])
            if has_more
            else None
        )
        return ArtistPage(items=items, next_cursor=next_cursor)

    async def get_artist_with_albums(self, artist_id: UUID) -> ArtistDetail:
        """`GET /api/v1/artists/{id}`: artista + discografía local (M6 §4.1)."""
        try:
            async with self._engine.connect() as connection:
                artist_row = (
                    await connection.execute(_SELECT_ARTIST_SQL, {"artist_id": artist_id})
                ).mappings().first()
                if artist_row is None:
                    raise UnknownArtistError(str(artist_id))

                album_rows = (
                    await connection.execute(
                        _SELECT_ALBUMS_BY_ARTIST_SQL, {"artist_id": artist_id}
                    )
                ).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el artista: la base de datos no respondió."
            ) from exc

        albums = tuple(
            AlbumSummary(
                id=row["id"],
                title=row["title"],
                release_date=row["release_date"],
                release_type=row["release_type"],
                edition=row["edition"],
                total_tracks=row["total_tracks"],
            )
            for row in album_rows
        )
        return ArtistDetail(
            id=artist_row["id"],
            name=artist_row["name"],
            disambiguation=artist_row["disambiguation"],
            albums=albums,
        )

    async def get_album_with_tracks(self, album_id: UUID) -> AlbumDetail:
        """`GET /api/v1/albums/{id}`: álbum + `TrackListItem`s (M6 §4).

        La disponibilidad se deriva en la **misma conexión** que el resto de la
        lectura (`load_track_availability`, `catalog/availability.py`), para no
        pedir una conexión más del pool ni pagar otro viaje por cada álbum.

        **No** da una vista consistente de las cuatro consultas, y conviene no
        creerlo: el motor está fijado a `READ COMMITTED` a propósito
        (`data/engine.py`, M4), donde **cada sentencia toma su propia
        instantánea**. Un asset que cambie de estado a mitad de esta lectura
        puede por tanto verse en una consulta y no en la anterior. Es aceptable
        aquí -- es una proyección de solo lectura, y la peor consecuencia es un
        estado de disponibilidad con un segundo de retraso -- y si algún día
        deja de serlo, lo que hace falta es una instantánea explícita, no un
        comentario que la dé por hecha.
        """
        try:
            async with self._engine.connect() as connection:
                album_row = (
                    await connection.execute(_SELECT_ALBUM_SQL, {"album_id": album_id})
                ).mappings().first()
                if album_row is None:
                    raise UnknownAlbumError(str(album_id))

                track_rows = (
                    await connection.execute(
                        _SELECT_ALBUM_TRACKS_SQL, {"album_id": album_id}
                    )
                ).mappings().all()

                track_ids = [row["id"] for row in track_rows]
                artists_by_track: dict[UUID, list[TrackArtistRef]] = defaultdict(list)
                if track_ids:
                    artist_rows = (
                        await connection.execute(
                            _SELECT_TRACK_ARTISTS_SQL, {"track_ids": track_ids}
                        )
                    ).mappings().all()
                    for row in artist_rows:
                        artists_by_track[row["track_id"]].append(
                            TrackArtistRef(
                                artist_id=row["artist_id"],
                                name=row["name"],
                                role=row["role"],
                                position=row["position"],
                            )
                        )

                availability_by_track = await load_track_availability(connection, track_ids)
                playable_asset_by_track = await load_playable_assets(connection, track_ids)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el álbum: la base de datos no respondió."
            ) from exc

        tracks = tuple(
            AlbumTrack(
                id=row["id"],
                title=row["title"],
                disc_no=row["disc_no"],
                track_no=row["track_no"],
                duration_ms=row["duration_ms_canonical"],
                variant=VariantFields(
                    version_type=row["version_type"],
                    explicitness=row["explicitness"],
                    version_label=row["version_label"],
                    remaster_year=row["remaster_year"],
                    is_official_audio=row["is_official_audio"],
                ),
                variant_key=row["variant_key"],
                availability=availability_by_track[row["id"]],
                playable_asset=playable_asset_by_track.get(row["id"]),
                artists=tuple(artists_by_track.get(row["id"], ())),
            )
            for row in track_rows
        )
        return AlbumDetail(
            id=album_row["id"],
            title=album_row["title"],
            primary_artist_id=album_row["primary_artist_id"],
            primary_artist_name=album_row["primary_artist_name"],
            release_date=album_row["release_date"],
            release_type=album_row["release_type"],
            edition=album_row["edition"],
            total_tracks=album_row["total_tracks"],
            tracks=tracks,
        )
