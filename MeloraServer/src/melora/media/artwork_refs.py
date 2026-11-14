"""Cadena de resolución de carátulas de una lista de pistas (M27 spec §1.6, S8a).

`track.artwork_id -> álbum.artwork_id -> artista principal.artwork_id -> null`.
Cada eslabón se resuelve a su superviviente **en la consulta** (`COALESCE(merged_into_id,
id)`), y toda la lista en **una sola** sentencia: el número de consultas no depende del
número de filas (T5). Dato compartido del catálogo: nada de aquí lee ni guarda nada de
ningún usuario; el firmante (usuario y sesión) sólo entra al construir la URL.

La URL lleva un ticket por usuario y sesión (R-M6): el objeto firmado **no se puede
reutilizar** entre sesiones ni guardar en una caché compartida.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import TextClause, bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_backfill import ArtworkBackfillQueue, BackfillEntity
from melora.media.artwork_models import ArtworkState
from melora.media.artwork_states import WireArtworkState, wire_status
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from melora.media.ticket import mint_artwork_ticket
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

Inherited = Literal["none", "album", "artist"]

#: Literal `{profile}`: el cliente lo sustituye por el perfil que necesita (spec §2.1).
_ARTWORK_URL_TEMPLATE: Final = "/api/v1/media/artwork/{artwork_id}/{{profile}}?ticket={ticket}"

#: `last_accessed_at` sólo se reescribe si tiene más de un día (spec §1.6).
_TOUCH_AFTER_DAYS: Final = 1


def _link_columns(prefix: str, artwork_column: str) -> tuple[str, str]:
    """(columnas del SELECT, JOINs) de un eslabón resuelto a su superviviente."""
    select = (
        f"{prefix}s.id AS {prefix}_id, {prefix}s.state AS {prefix}_state, "
        f"{prefix}s.blurhash AS {prefix}_blurhash, "
        f"{prefix}s.content_hash AS {prefix}_content_hash, "
        f"{prefix}s.evicted_at IS NOT NULL AS {prefix}_evicted"
    )
    join = (
        f"LEFT JOIN artwork {prefix}a ON {prefix}a.id = {artwork_column} "
        f"LEFT JOIN artwork {prefix}s ON {prefix}s.id = COALESCE({prefix}a.merged_into_id, {prefix}a.id)"
    )
    return select, join


_LINKS: Final = (
    ("t", "t.artwork_id"),  # la pista
    ("al", "alb.artwork_id"),  # su álbum
    ("ar", "art.artwork_id"),  # su artista principal
    ("aa", "alart.artwork_id"),  # el artista principal de su álbum
)
_LINK_PARTS: Final = [_link_columns(prefix, column) for prefix, column in _LINKS]
_LINK_SELECTS: Final = ", ".join(select for select, _ in _LINK_PARTS)
_LINK_JOINS: Final = " ".join(join for _, join in _LINK_PARTS)

# El álbum se elige igual que `local_track_metadata` (el más antiguo, luego por id): la
# carátula del objeto `album` tiene que ser la del álbum que ese mismo objeto nombra.
_OLDEST_ALBUM_LATERAL: Final = (
    "LEFT JOIN LATERAL ("
    "  SELECT al.id, al.artwork_id, al.primary_artist_id "
    "  FROM album_track at JOIN album al ON al.id = at.album_id "
    "  WHERE at.track_id = t.id "
    "  ORDER BY al.release_date ASC NULLS LAST, al.id ASC LIMIT 1"
    ") alb ON TRUE "
)
_SELECT_CHAINS_SQL = text(
    f"SELECT t.id AS track_id, alb.id AS album_id, {_LINK_SELECTS} "
    "FROM track t "
    f"{_OLDEST_ALBUM_LATERAL}"
    "LEFT JOIN artist art ON art.id = t.primary_artist_id "
    "LEFT JOIN artist alart ON alart.id = alb.primary_artist_id "
    f"{_LINK_JOINS} "
    "WHERE t.id IN :track_ids"
).bindparams(bindparam("track_ids", expanding=True))

# Teselas del mosaico de playlists (M28 §2.1): las primeras `scan_limit` posiciones de
# cada lista, de **este** usuario y no borrada. Misma cadena que las pistas.
_SELECT_PLAYLIST_TILES_SQL = text(
    f"SELECT pi.playlist_id AS group_id, {_LINK_SELECTS} "
    "FROM playlist_item pi "
    "JOIN playlist p ON p.id = pi.playlist_id "
    "AND p.user_id = :user_id AND p.deleted_at IS NULL "
    "JOIN track t ON t.id = pi.track_id "
    f"{_OLDEST_ALBUM_LATERAL}"
    "LEFT JOIN artist art ON art.id = t.primary_artist_id "
    "LEFT JOIN artist alart ON alart.id = alb.primary_artist_id "
    f"{_LINK_JOINS} "
    "WHERE pi.playlist_id IN :playlist_ids AND pi.position < :scan_limit "
    "ORDER BY pi.playlist_id, pi.position"
).bindparams(bindparam("playlist_ids", expanding=True))

# Teselas del mosaico de los mixes (M23b S14): las primeras `scan_limit` posiciones de la
# generación **vigente** de cada mix de **este** usuario. Misma cadena que las pistas.
# La carátula sale de la pista **viva** (`COALESCE(merged_into_id, id)`, spec m24d §4.2) y sólo de su primera
# aparición: `mix_item` no se reescribe al fusionar y A y B juntas repetirían la carátula. La deduplicación va
# **antes** de `scan_limit` y el tope cuenta pistas vivas distintas (`live_rank`), no `position` cruda: así el
# duplicado no gasta una de las posiciones escaneadas ni deja menos mosaicos de los pedidos. Un solo salto a propósito: 0071 comprime las cadenas
# (`test_chain_is_compressed_to_one_hop`); si apareciera `TrackAlias` (ADR-0001, no implementada) habría que
# revisar este sitio.
_SELECT_MIX_TILES_SQL = text(
    f"SELECT mi.mix_id AS group_id, {_LINK_SELECTS} "
    "FROM ("
    "SELECT firsts.mix_id, firsts.live_id, firsts.position FROM ("
    "SELECT ranked.mix_id, ranked.live_id, ranked.position, "
    "row_number() OVER (PARTITION BY ranked.mix_id ORDER BY ranked.position) AS live_rank FROM ("
    "SELECT mi0.mix_id, COALESCE(t0.merged_into_id, t0.id) AS live_id, mi0.position, "
    "row_number() OVER (PARTITION BY mi0.mix_id, COALESCE(t0.merged_into_id, t0.id) "
    "ORDER BY mi0.position) AS occurrence "
    "FROM mix_item mi0 "
    "JOIN mix m ON m.id = mi0.mix_id AND m.user_id = :user_id "
    "AND mi0.generation = m.current_generation "
    "JOIN track t0 ON t0.id = mi0.track_id "
    "WHERE mi0.mix_id IN :mix_ids"
    ") ranked WHERE ranked.occurrence = 1"
    ") firsts WHERE firsts.live_rank <= :scan_limit"
    ") mi "
    "JOIN track t ON t.id = mi.live_id "
    f"{_OLDEST_ALBUM_LATERAL}"
    "LEFT JOIN artist art ON art.id = t.primary_artist_id "
    "LEFT JOIN artist alart ON alart.id = alb.primary_artist_id "
    f"{_LINK_JOINS} "
    "ORDER BY mi.mix_id, mi.position"
).bindparams(bindparam("mix_ids", expanding=True))

# Variante con el álbum fijado: la página de un álbum nombra **ese** álbum en
# `track.album`, y una pista de compilación puede estar en varios. Sin fijarlo, la
# carátula saldría del «más antiguo» y `inherited: "album"` hablaría de otro.
_SELECT_PINNED_ALBUM_CHAINS_SQL = text(
    f"SELECT t.id AS track_id, alb.id AS album_id, {_LINK_SELECTS} "
    "FROM track t "
    "LEFT JOIN LATERAL ("
    "  SELECT al.id, al.artwork_id, al.primary_artist_id "
    "  FROM album_track at JOIN album al ON al.id = at.album_id "
    "  WHERE at.track_id = t.id AND al.id = :pinned_album_id "
    ") alb ON TRUE "
    "LEFT JOIN artist art ON art.id = t.primary_artist_id "
    "LEFT JOIN artist alart ON alart.id = alb.primary_artist_id "
    f"{_LINK_JOINS} "
    "WHERE t.id IN :track_ids"
).bindparams(bindparam("track_ids", expanding=True))

# Un álbum: su carátula y, si no tiene, la de su artista principal.
_ALBUM_LINK_PARTS: Final = [_link_columns("al", "alb.artwork_id"), _link_columns("aa", "alart.artwork_id")]
_SELECT_ALBUM_CHAINS_SQL = text(
    "SELECT alb.id AS owner_id, "
    + ", ".join(select for select, _ in _ALBUM_LINK_PARTS)
    + " FROM album alb "
    "LEFT JOIN artist alart ON alart.id = alb.primary_artist_id "
    + " ".join(join for _, join in _ALBUM_LINK_PARTS)
    + " WHERE alb.id IN :owner_ids"
).bindparams(bindparam("owner_ids", expanding=True))

# Un artista: sólo la suya.
_ARTIST_LINK_PART: Final = _link_columns("ar", "art.artwork_id")
_SELECT_ARTIST_CHAINS_SQL = text(
    f"SELECT art.id AS owner_id, {_ARTIST_LINK_PART[0]} "
    f"FROM artist art {_ARTIST_LINK_PART[1]} "
    "WHERE art.id IN :owner_ids"
).bindparams(bindparam("owner_ids", expanding=True))

# Carátulas externas: se conoce el id de la fila (lo devolvió `upsert_sources`).
_SELECT_BY_ARTWORK_ID_SQL = text(
    "SELECT a.id AS requested_id, s.id AS survivor_id, s.state, s.blurhash, "
    "s.evicted_at IS NOT NULL AS is_evicted "
    "FROM artwork a JOIN artwork s ON s.id = COALESCE(a.merged_into_id, a.id) "
    "WHERE a.id IN :artwork_ids"
).bindparams(bindparam("artwork_ids", expanding=True))

_SELECT_ALIASES_SQL = text(
    "SELECT id FROM artwork WHERE merged_into_id IN :artwork_ids LIMIT :max_rows"
).bindparams(bindparam("artwork_ids", expanding=True))

# Un solo UPDATE por respuesta. Sobre la superviviente: es la fila que se sirve.
_TOUCH_SQL = text(
    "UPDATE artwork SET last_accessed_at = now() "
    "WHERE id IN :artwork_ids "
    f"AND (last_accessed_at < now() - interval '{_TOUCH_AFTER_DAYS} day' "
    "OR (evicted_at IS NOT NULL AND last_accessed_at <= evicted_at))"
).bindparams(bindparam("artwork_ids", expanding=True))


@dataclass(frozen=True, slots=True)
class ArtworkRef:
    """La carátula de la superviviente y de qué eslabón salió."""

    artwork_id: UUID
    state: WireArtworkState
    blurhash: str | None
    inherited: Inherited


@dataclass(frozen=True, slots=True)
class TrackArtworkRefs:
    """`track.artwork` y `track.album.artwork`; `None` = la cadena no da nada."""

    track: ArtworkRef | None
    album: ArtworkRef | None


@dataclass(frozen=True, slots=True)
class _Link:
    artwork_id: UUID
    internal_state: str
    blurhash: str | None
    is_evicted: bool


@dataclass(frozen=True, slots=True)
class ArtworkSigner:
    """Quién pide, explícito: nunca se lee de un global (R-M6, A1).

    El reloj va dentro para que todas las filas de una respuesta compartan `expires_at`.
    """

    user_id: UUID
    session_id: UUID
    keyring: Keyring
    now: datetime

    def sign(self, artwork_id: UUID) -> tuple[str, datetime]:
        return mint_artwork_ticket(
            self.keyring,
            user_id=self.user_id,
            session_id=self.session_id,
            artwork_id=str(artwork_id),
            now=self.now,
        )


def artwork_url(artwork_id: UUID, ticket: str) -> str:
    return _ARTWORK_URL_TEMPLATE.format(artwork_id=artwork_id, ticket=quote(ticket, safe=""))


def _read_link(row: dict[str, object], prefix: str) -> _Link | None:
    artwork_id = row[f"{prefix}_id"]
    if artwork_id is None:
        return None
    return _Link(
        artwork_id=artwork_id,  # type: ignore[arg-type]
        internal_state=str(row[f"{prefix}_state"]),
        blurhash=row[f"{prefix}_blurhash"],  # type: ignore[arg-type]
        is_evicted=bool(row[f"{prefix}_evicted"]),
    )


def pick_artwork(chain: Sequence[tuple[Inherited, _Link | None]]) -> ArtworkRef | None:
    """El primer eslabón no nulo que no sea `permanently_unavailable` (R-L3).

    Si todos los no nulos lo son, sale el primero con `unavailable` (§2.2: «casi nunca
    llega»); con la cadena vacía, `None`.
    """
    present = [(inherited, link) for inherited, link in chain if link is not None]
    usable = [
        pair
        for pair in present
        if pair[1].internal_state != ArtworkState.PERMANENTLY_UNAVAILABLE
    ]
    chosen = (usable or present[:1])
    if not chosen:
        return None
    inherited, link = chosen[0]
    status = wire_status(link.internal_state, is_evicted=link.is_evicted, blurhash=link.blurhash)
    return ArtworkRef(
        artwork_id=link.artwork_id,
        state=status.state,
        blurhash=status.blurhash,
        inherited=inherited,
    )


def chains_from_row(row: dict[str, object]) -> TrackArtworkRefs:
    track_link = _read_link(row, "t")
    album_link = _read_link(row, "al")
    track_artist_link = _read_link(row, "ar")
    album_artist_link = _read_link(row, "aa")
    return TrackArtworkRefs(
        track=pick_artwork(
            [("none", track_link), ("album", album_link), ("artist", track_artist_link)]
        ),
        album=pick_artwork([("none", album_link), ("artist", album_artist_link)]),
    )


#: Teselas que forman un mosaico completo (M28 §2.1).
MOSAIC_TILES: Final = 4


def _is_tile_candidate(ref: ArtworkRef) -> bool:
    return ref.state == "available" or (ref.state == "pending" and ref.blurhash is not None)


def pick_tiles(pairs: Sequence[tuple[ArtworkRef, str | None] | None]) -> list[ArtworkRef]:
    """Las teselas de una playlist, en orden, a partir de `(ref, content_hash)` por pista.

    Válida: `available`, o `pending` con BlurHash. Distinta: por `content_hash` y, si no
    lo tiene, por `artwork_id`. Con 4 distintas, 4; con 1 a 3, sólo la primera (un
    mosaico a medias parece roto); con 0, `[]`. `None` = pista sin cadena.
    """
    distinct: dict[str, ArtworkRef] = {}
    for pair in pairs:
        if pair is None:
            continue
        ref, content_hash = pair
        if not _is_tile_candidate(ref):
            continue
        distinct.setdefault(content_hash or str(ref.artwork_id), ref)
        if len(distinct) == MOSAIC_TILES:
            return list(distinct.values())
    return list(distinct.values())[:1]


def _tiles_by_group(
    rows: Sequence[dict[str, object]], group_ids: Sequence[UUID]
) -> dict[UUID, list[ArtworkRef]]:
    """Las teselas por grupo (playlist o mix) a partir de filas `group_id` + cadena, ya ordenadas."""
    pairs: dict[UUID, list[tuple[ArtworkRef, str | None]]] = {gid: [] for gid in group_ids}
    for row in rows:
        ref = chains_from_row(row).track
        if ref is None:
            continue
        # El hash es el del eslabón del que salió `ref`, no el de la pista sin más.
        content_hash = next(
            (
                row[f"{prefix}_content_hash"]
                for prefix, _ in _LINKS
                if row[f"{prefix}_id"] == ref.artwork_id
            ),
            None,
        )
        pairs[row["group_id"]].append((ref, content_hash))  # type: ignore[index,arg-type]
    return {gid: pick_tiles(items) for gid, items in pairs.items()}


class ArtworkRefs:
    """Consulta con el motor de `melora_app`; `touch` es la única escritura."""

    def __init__(
        self,
        engine: AsyncEngine,
        backfill_queue: ArtworkBackfillQueue | None = None,
        keyring_provider: Callable[[], Keyring] | None = None,
    ) -> None:
        """`keyring_provider`: sólo la instancia con cola acuña ids virtuales (spec D-252, M2)."""
        self._engine = engine
        self._backfill_queue = backfill_queue
        self._keyring_provider = keyring_provider

    def virtual_ref(self, kind: VirtualArtworkKind, entity_id: UUID) -> ArtworkRef | None:
        """El `V` pendiente de una entidad sin carátula; `None` en una instancia que no acuña."""
        if self._keyring_provider is None:
            return None
        try:
            keyring = self._keyring_provider()
        except ConfigurationError as exc:
            raise DatabaseUnavailableError("El servidor no puede firmar carátulas.") from exc
        return ArtworkRef(
            artwork_id=virtual_artwork_id(keyring, kind, entity_id),
            state="pending",
            blurhash=None,
            inherited="none",
        )

    async def _select_rows(self, statement: TextClause, params: dict[str, object]) -> list[dict[str, object]]:
        try:
            async with self._engine.connect() as connection:
                result = await connection.execute(statement, params)
                return [dict(row) for row in result.mappings().all()]
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo resolver las carátulas: la base de datos no respondió."
            ) from exc

    async def resolve_for_tracks(
        self, track_ids: Sequence[UUID], *, pinned_album_id: UUID | None = None
    ) -> dict[UUID, TrackArtworkRefs]:
        """Una consulta para toda la lista. Una pista desconocida no aparece.

        `pinned_album_id`: la página de ese álbum; `track.album` es **ese** álbum.
        """
        unique_ids = list(dict.fromkeys(track_ids))
        if not unique_ids:
            return {}
        if pinned_album_id is None:
            rows = await self._select_rows(_SELECT_CHAINS_SQL, {"track_ids": unique_ids})
        else:
            rows = await self._select_rows(
                _SELECT_PINNED_ALBUM_CHAINS_SQL,
                {"track_ids": unique_ids, "pinned_album_id": pinned_album_id},
            )
        if self._backfill_queue is not None:
            self._backfill_queue.enqueue_many(
                BackfillEntity.TRACK, [row["track_id"] for row in rows if row["t_id"] is None]  # type: ignore[misc]
            )
        return {row["track_id"]: self._with_virtual(row) for row in rows}  # type: ignore[misc]

    def _with_virtual(self, row: dict[str, object]) -> TrackArtworkRefs:
        """La cadena de la fila; donde sale `None`, el `V` de la entidad (por su clave primaria)."""
        chains = chains_from_row(row)
        track = chains.track
        if track is None:
            track = self.virtual_ref(VirtualArtworkKind.TRACK, row["track_id"])  # type: ignore[arg-type]
        album = chains.album
        if album is None and row["album_id"] is not None:
            album = self.virtual_ref(VirtualArtworkKind.ALBUM, row["album_id"])  # type: ignore[arg-type]
        return TrackArtworkRefs(track=track, album=album)

    async def resolve_playlist_tiles(
        self, user_id: UUID, playlist_ids: Sequence[UUID], scan_limit: int
    ) -> dict[UUID, list[ArtworkRef]]:
        """Una consulta para N playlists; cada id pedido aparece, con `[]` si no hay teselas.

        Las ajenas o borradas también dan `[]` (el filtro por usuario va en la sentencia).
        No acuña ids virtuales ni encola backfill: una lista sin carátulas no las pide.
        """
        unique_ids = list(dict.fromkeys(playlist_ids))
        if not unique_ids:
            return {}
        rows = await self._select_rows(
            _SELECT_PLAYLIST_TILES_SQL,
            {"user_id": user_id, "playlist_ids": unique_ids, "scan_limit": scan_limit},
        )
        return _tiles_by_group(rows, unique_ids)

    async def resolve_mix_tiles(
        self, user_id: UUID, mix_ids: Sequence[UUID], scan_limit: int
    ) -> dict[UUID, list[ArtworkRef]]:
        """Como `resolve_playlist_tiles`, para mixes: sólo la generación vigente, sólo de `user_id`."""
        unique_ids = list(dict.fromkeys(mix_ids))
        if not unique_ids:
            return {}
        rows = await self._select_rows(
            _SELECT_MIX_TILES_SQL,
            {"user_id": user_id, "mix_ids": unique_ids, "scan_limit": scan_limit},
        )
        return _tiles_by_group(rows, unique_ids)

    async def resolve_for_albums(
        self, album_ids: Sequence[UUID]
    ) -> dict[UUID, ArtworkRef | None]:
        """Una consulta: álbum -> artista principal. Un álbum desconocido no aparece."""
        unique_ids = list(dict.fromkeys(album_ids))
        if not unique_ids:
            return {}
        rows = await self._select_rows(_SELECT_ALBUM_CHAINS_SQL, {"owner_ids": unique_ids})
        return {
            row["owner_id"]: pick_artwork(  # type: ignore[misc]
                [("none", _read_link(row, "al")), ("artist", _read_link(row, "aa"))]
            )
            or self.virtual_ref(VirtualArtworkKind.ALBUM, row["owner_id"])  # type: ignore[arg-type]
            for row in rows
        }

    async def resolve_for_artists(
        self, artist_ids: Sequence[UUID]
    ) -> dict[UUID, ArtworkRef | None]:
        """Una consulta. Un artista desconocido no aparece."""
        unique_ids = list(dict.fromkeys(artist_ids))
        if not unique_ids:
            return {}
        rows = await self._select_rows(_SELECT_ARTIST_CHAINS_SQL, {"owner_ids": unique_ids})
        if self._backfill_queue is not None:
            self._backfill_queue.enqueue_many(
                BackfillEntity.ARTIST, [row["owner_id"] for row in rows if row["ar_id"] is None]  # type: ignore[misc]
            )
        return {
            row["owner_id"]: pick_artwork([("none", _read_link(row, "ar"))])  # type: ignore[misc]
            or self.virtual_ref(VirtualArtworkKind.ARTIST, row["owner_id"])  # type: ignore[arg-type]
            for row in rows
        }

    async def resolve_for_artwork_ids(
        self, artwork_ids: Sequence[UUID]
    ) -> dict[UUID, ArtworkRef]:
        """Una consulta por ids de carátula (las externas no tienen pista, álbum ni artista).

        La clave es el id pedido; el `ArtworkRef` lleva el de la superviviente, que es el
        que se firma y se sirve. Un id desconocido no aparece.
        """
        unique_ids = list(dict.fromkeys(artwork_ids))
        if not unique_ids:
            return {}
        rows = await self._select_rows(_SELECT_BY_ARTWORK_ID_SQL, {"artwork_ids": unique_ids})
        refs: dict[UUID, ArtworkRef] = {}
        for row in rows:
            status = wire_status(
                str(row["state"]), is_evicted=bool(row["is_evicted"]), blurhash=row["blurhash"]  # type: ignore[arg-type]
            )
            refs[row["requested_id"]] = ArtworkRef(  # type: ignore[index]
                artwork_id=row["survivor_id"],  # type: ignore[arg-type]
                state=status.state,
                blurhash=status.blurhash,
                inherited="none",
            )
        return refs

    async def aliases_of(self, artwork_ids: Sequence[UUID], max_rows: int) -> list[UUID]:
        """Ids fusionados en alguno de `artwork_ids` (p. ej. un `V` cuyo `R` acaba de publicarse)."""
        if not artwork_ids or max_rows <= 0:
            return []
        rows = await self._select_rows(
            _SELECT_ALIASES_SQL, {"artwork_ids": list(artwork_ids), "max_rows": max_rows}
        )
        return [row["id"] for row in rows]  # type: ignore[misc]

    async def touch(self, artwork_ids: Iterable[UUID]) -> None:
        """`last_accessed_at` de las carátulas servidas, en **una** sentencia.

        Se llama **después** de responder y fuera de la transacción de lectura. Un fallo
        sólo retrasa el reloj del TTL: se registra y no tumba la respuesta.
        """
        unique_ids = list(dict.fromkeys(artwork_ids))
        if not unique_ids:
            return
        try:
            async with self._engine.begin() as connection:
                await connection.execute(_TOUCH_SQL, {"artwork_ids": unique_ids})
        except (OSError, SQLAlchemyError):
            logger.warning("artwork: no se pudo actualizar last_accessed_at (%d ids)", len(unique_ids))


def served_artwork_ids(refs: Iterable[TrackArtworkRefs]) -> list[UUID]:
    """Ids que una respuesta va a mostrar, sin repetir, para `touch`."""
    ids: dict[UUID, None] = {}
    for item in refs:
        for ref in (item.track, item.album):
            if ref is not None:
                ids[ref.artwork_id] = None
    return list(ids)
