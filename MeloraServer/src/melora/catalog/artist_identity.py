"""Qué artista usa una pista nueva (M10 S23; ADR-0025 §3; D-206).

Id exacto primero, nunca el nombre. Con el id de YouTube Music se reutiliza el
artista de `artist_provider_ref`; sin id, o con un id que aún no conocemos, el
artista es nuevo. Dos artistas con el mismo nombre normalizado son dos artistas:
unirlos por nombre fusionaba homónimos, y lo no confirmado es un artista nuevo.

Todo ocurre en la transacción del llamador y sin E/S de red.
"""

from __future__ import annotations

import enum
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.normalization import normalize_name
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_artist import lock_live_artist_id

logger = logging.getLogger(__name__)

YOUTUBE_MUSIC_PROVIDER = "youtube_music"
_PROVIDER_DECLARED = "provider_declared"
_PENDING = "pending"
# Relleno de la clave de orden cuando `seen_at` es nulo; el booleano anterior ya los pone últimos.
_NO_DATE = datetime.min.replace(tzinfo=UTC)

_SELECT_REF_SQL = text(
    "SELECT artist_id FROM artist_provider_ref "
    "WHERE provider = :provider AND external_id = :external_id"
)
# Lee el nombre del artista de una pista por id; no busca artistas por nombre (D-206).
_SELECT_PRIMARY_ARTIST_SQL = text(
    "SELECT track.primary_artist_id AS artist_id, artist.name_normalized "
    "FROM track JOIN artist ON artist.id = track.primary_artist_id "
    "WHERE track.id = :track_id"
)
_SELECT_ARTIST_REF_SQL = text(
    "SELECT 1 FROM artist_provider_ref WHERE artist_id = :artist_id AND provider = :provider "
    "LIMIT 1"
)
_INSERT_ARTIST_SQL = text(
    "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
    "created_at) VALUES (:id, :name, :name_normalized, NULL, :normalizer_version, now())"
)
_INSERT_REF_SQL = text(
    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
    "VALUES (:artist_id, :provider, :external_id, :confidence) "
    "ON CONFLICT (provider, external_id) DO NOTHING RETURNING artist_id"
)
_ENQUEUE_LOOKUP_SQL = text(
    "INSERT INTO musicbrainz_lookup (channel_id, status) VALUES (:channel_id, :status) "
    "ON CONFLICT (channel_id) DO NOTHING"
)


class _ChannelTakenByAnotherRequest(Exception):
    """Señal interna: otra petición registró el canal entre la lectura y la inserción.

    Una excepción y no un `return` porque tiene que deshacer el punto de
    guardado: así el artista que acabamos de insertar no queda huérfano (la
    aplicación no tiene `DELETE`).
    """


async def resolve_artist_for_insert(
    connection: AsyncConnection,
    *,
    youtube_music_id: str | None,
    artist_name: str,
    artist_name_normalized: str,
    normalizer_version: int,
) -> uuid.UUID:
    if youtube_music_id is None:
        return await _insert_artist(
            connection, artist_name, artist_name_normalized, normalizer_version
        )

    # Se bloquea solo en las ramas que devuelven un artista que YA existía (este `known` y `winner`):
    # una fila recién insertada en esta transacción no puede estar fusionada. El bloqueo sigue al
    # `merged_into_id` y devuelve el artista vivo, y dura hasta el fin de la transacción del llamante,
    # que es donde escribe (S10b).
    known = await _artist_of_channel(connection, youtube_music_id)
    if known is not None:
        return await lock_live_artist_id(connection, known)

    try:
        async with connection.begin_nested():
            artist_id = await _insert_artist(
                connection, artist_name, artist_name_normalized, normalizer_version
            )
            inserted = await connection.scalar(
                _INSERT_REF_SQL,
                {
                    "artist_id": artist_id,
                    "provider": YOUTUBE_MUSIC_PROVIDER,
                    "external_id": youtube_music_id,
                    "confidence": _PROVIDER_DECLARED,
                },
            )
            if inserted is None:
                raise _ChannelTakenByAnotherRequest
    except _ChannelTakenByAnotherRequest:
        winner = await _artist_of_channel(connection, youtube_music_id)
        if winner is None:
            # La referencia no tiene `DELETE` para la aplicación: no debería ocurrir.
            raise DatabaseUnavailableError(
                "La referencia que ganó la carrera no se encuentra al releerla."
            ) from None
        return await lock_live_artist_id(connection, winner)

    await connection.execute(
        _ENQUEUE_LOOKUP_SQL, {"channel_id": youtube_music_id, "status": _PENDING}
    )
    return artist_id


class RefOutcome(enum.Enum):
    INSERTED = "inserted"
    ARTIST_ALREADY_HAS_REF = "artist_already_has_ref"
    CHANNEL_OWNED_BY_OTHER = "channel_owned_by_other"
    LOST_RACE = "lost_race"


async def record_youtube_music_ref_if_absent(
    connection: AsyncConnection, *, track_id: uuid.UUID, channel_id: str, credited_name: str
) -> bool:
    """Apunta el canal al artista principal de la pista, si éste no tiene ya uno (§7.12).

    Devuelve si se escribió. No escribe, y no es un error, cuando la pista no
    existe, cuando su artista ya tiene referencia de YouTube Music, o cuando el
    canal es de otro artista (no hay fusión de artistas hasta M24; se cuenta en
    el log sin ids). Corre en la transacción del llamador y encola la consulta
    de MusicBrainz sólo si insertó.

    Salvaguarda tras decidir la coincidencia (no es identidad por nombre, D-206):
    el crédito del canal debe normalizar igual que el nombre del artista
    principal. Un artista anterior a S23 puede llevar un nombre unido
    («A & B») y asignarle el canal de A sería permanente.
    """
    row = (
        await connection.execute(_SELECT_PRIMARY_ARTIST_SQL, {"track_id": track_id})
    ).one_or_none()
    if row is None:
        return False
    if normalize_name(credited_name) != row.name_normalized:
        logger.info("artist_identity: el crédito del canal no coincide con el artista, no se escribe")
        return False
    outcome = await record_ref_for_artist(connection, artist_id=row.artist_id, channel_id=channel_id)
    return outcome is RefOutcome.INSERTED


async def record_ref_for_artist(
    connection: AsyncConnection, *, artist_id: uuid.UUID, channel_id: str
) -> RefOutcome:
    """Escribe `(artist_id, youtube_music, channel_id)` y encola MusicBrainz, o dice por qué no.

    Compartida por la coincidencia confirmada (§7.12) y el relleno (S24).

    Bloquea aquí y no en el llamador porque el `artist_id` llega de fuera, de una lectura
    anterior (el relleno lo lee en otra transacción): así se protegen todos los llamadores
    y la referencia se cuelga del artista vivo, no del absorbido (S10b). Debe ir en la
    transacción de la escritura.
    """
    artist_id = await lock_live_artist_id(connection, artist_id)
    has_reference = await connection.scalar(
        _SELECT_ARTIST_REF_SQL, {"artist_id": artist_id, "provider": YOUTUBE_MUSIC_PROVIDER}
    )
    if has_reference is not None:
        return RefOutcome.ARTIST_ALREADY_HAS_REF
    if await _artist_of_channel(connection, channel_id) is not None:
        logger.info("artist_identity: canal ya asignado a otro artista, no se escribe nada")
        return RefOutcome.CHANNEL_OWNED_BY_OTHER
    inserted = await connection.scalar(
        _INSERT_REF_SQL,
        {
            "artist_id": artist_id,
            "provider": YOUTUBE_MUSIC_PROVIDER,
            "external_id": channel_id,
            "confidence": _PROVIDER_DECLARED,
        },
    )
    if inserted is None:
        return RefOutcome.LOST_RACE
    await connection.execute(_ENQUEUE_LOOKUP_SQL, {"channel_id": channel_id, "status": _PENDING})
    return RefOutcome.INSERTED


async def channel_is_owned(connection: AsyncConnection, channel_id: str) -> bool:
    """Para el `--dry-run` del relleno: lectura pura."""
    return await _artist_of_channel(connection, channel_id) is not None


async def _artist_of_channel(connection: AsyncConnection, channel_id: str) -> uuid.UUID | None:
    return await connection.scalar(
        _SELECT_REF_SQL, {"provider": YOUTUBE_MUSIC_PROVIDER, "external_id": channel_id}
    )


async def _insert_artist(
    connection: AsyncConnection, name: str, name_normalized: str, normalizer_version: int
) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        _INSERT_ARTIST_SQL,
        {
            "id": artist_id,
            "name": name,
            "name_normalized": name_normalized,
            "normalizer_version": normalizer_version,
        },
    )
    return artist_id


# D-205 (ADR-0025 §5): un canal externo ES el artista A si su id de YTM está
# mapeado a A, o si su búsqueda en MusicBrainz resuelta da un MBID mapeado a A.
# `external_id` de un MBID se guarda como el texto canónico del uuid.
_RESOLVE_CHANNELS_SQL = text(
    "SELECT ids.browse_id, COALESCE(yt.artist_id, mb.artist_id) AS artist_id "
    "FROM unnest(CAST(:browse_ids AS text[])) AS ids(browse_id) "
    "LEFT JOIN artist_provider_ref yt "
    "  ON yt.provider = 'youtube_music' AND yt.external_id = ids.browse_id "
    "LEFT JOIN musicbrainz_lookup lookup "
    "  ON lookup.channel_id = ids.browse_id AND lookup.status = 'resolved' "
    "     AND lookup.mbid IS NOT NULL "
    "LEFT JOIN artist_provider_ref mb "
    "  ON mb.provider = 'musicbrainz' AND mb.external_id = CAST(lookup.mbid AS text) "
    "WHERE COALESCE(yt.artist_id, mb.artist_id) IS NOT NULL"
)
_CHANNELS_OF_ARTIST_SQL = text(
    "SELECT external_id AS browse_id FROM artist_provider_ref "
    "WHERE artist_id = :artist_id AND provider = 'youtube_music' "
    "UNION "
    "SELECT lookup.channel_id FROM artist_provider_ref mb "
    "JOIN musicbrainz_lookup lookup "
    "  ON CAST(lookup.mbid AS text) = mb.external_id AND lookup.status = 'resolved' "
    "WHERE mb.artist_id = :artist_id AND mb.provider = 'musicbrainz' "
    # `resolve_catalog_artists` prefiere la referencia de YTM: un canal con
    # referencia propia no es de este artista aunque su MBID lo sea.
    "AND NOT EXISTS (SELECT 1 FROM artist_provider_ref own "
    "  WHERE own.provider = 'youtube_music' AND own.external_id = lookup.channel_id)"
)


async def resolve_catalog_artists(
    connection: AsyncConnection, browse_ids: list[str]
) -> dict[str, uuid.UUID]:
    """`{browse_id: artist_id}` de los canales con identidad confirmada; el resto no aparece."""
    if not browse_ids:
        return {}
    result = await connection.execute(_RESOLVE_CHANNELS_SQL, {"browse_ids": list(browse_ids)})
    artist_of_channel = {row.browse_id: row.artist_id for row in result}
    # El id sale al cliente: con el agujero de `docs/improvements.md` §52 una
    # referencia creada sobre un artista ya fusionado haría abrir una página 404.
    live_of = await resolve_live_artist_ids(connection, list(set(artist_of_channel.values())))
    return {channel: live_of[artist] for channel, artist in artist_of_channel.items()}


_TIER_OWN_REF = 1
_TIER_VIA_MUSICBRAINZ = 2
_BROWSE_REFS_OF_ARTISTS_SQL = text(
    f"SELECT artist_id, external_id AS browse_id, first_seen_at AS seen_at, "
    f"{_TIER_OWN_REF} AS tier FROM artist_provider_ref "
    "WHERE provider = 'youtube_music' AND artist_id = ANY(:artist_ids) "
    "UNION ALL "
    f"SELECT mb.artist_id, lookup.channel_id, lookup.checked_at, {_TIER_VIA_MUSICBRAINZ} "
    "FROM artist_provider_ref mb "
    "JOIN musicbrainz_lookup lookup "
    "  ON CAST(lookup.mbid AS text) = mb.external_id AND lookup.status = 'resolved' "
    "WHERE mb.provider = 'musicbrainz' AND mb.artist_id = ANY(:artist_ids) "
    # Misma regla que `_CHANNELS_OF_ARTIST_SQL`: un canal con referencia propia
    # es de su dueño aunque su MBID coincida con el de otro artista.
    "AND NOT EXISTS (SELECT 1 FROM artist_provider_ref own "
    "  WHERE own.provider = 'youtube_music' AND own.external_id = lookup.channel_id)"
)


async def browse_ids_of_artists(
    connection: AsyncConnection, artist_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """`{artist_id: browse_id}` con el canal de YouTube Music de cada artista; sin canal, no aparece.

    Una consulta para todo el lote, con la misma preferencia que
    `resolve_catalog_artists`: primero la referencia propia de YouTube Music y,
    sólo si el artista no tiene ninguna, un canal resuelto por MusicBrainz.
    Con varios candidatos del mismo nivel gana el visto antes (`first_seen_at`;
    en MusicBrainz, `checked_at`, que puede ser nulo y entonces va el último) y,
    a igualdad, el id de canal menor (M10 v2 §8.5): la elección es estable
    aunque lleguen canales nuevos.
    """
    if not artist_ids:
        return {}
    result = await connection.execute(_BROWSE_REFS_OF_ARTISTS_SQL, {"artist_ids": list(artist_ids)})
    best: dict[uuid.UUID, tuple[int, bool, datetime, str]] = {}
    for row in result:
        candidate = (row.tier, row.seen_at is None, row.seen_at or _NO_DATE, row.browse_id)
        if row.artist_id not in best or candidate < best[row.artist_id]:
            best[row.artist_id] = candidate
    return {artist_id: key[3] for artist_id, key in best.items()}


async def channels_of_artist(connection: AsyncConnection, artist_id: uuid.UUID) -> list[str]:
    """Canales de YTM que son este artista (la dirección inversa de `resolve_catalog_artists`)."""
    result = await connection.execute(_CHANNELS_OF_ARTIST_SQL, {"artist_id": artist_id})
    return [row.browse_id for row in result]


#: Techo de saltos al seguir `artist.merged_into_id`; mismo valor y mismo motivo
#: que `_MAX_MERGE_CHAIN_DEPTH` de las pistas (`acquisition/store.py`).
_MAX_ARTIST_MERGE_CHAIN_DEPTH = 20

_SELECT_ARTIST_MERGED_INTO_SQL = text("SELECT merged_into_id FROM artist WHERE id = :artist_id")
_SELECT_ARTIST_MERGED_INTO_MANY_SQL = text(
    "SELECT id, merged_into_id FROM artist WHERE id = ANY(:ids)"
)


async def resolve_live_artist_id(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    """El artista **vivo** que hoy representa a `artist_id`, siguiendo `artist.merged_into_id`.

    Sigue **cadenas** (A en B, B en C devuelve C) aunque el merge de artistas
    (0074) vaya a comprimirlas a un salto: el techo de saltos y la detección de
    ciclo protegen de un dato corrupto, y un bucle aquí colgaría la petición.
    Un id sin fusionar, o que no existe, se devuelve tal cual. No bloquea: es
    para lecturas (los escritores usarán el resolvedor que bloquea, S10b).
    Un ciclo o una cadena que no termina lanza `DatabaseUnavailableError`.
    """
    current = artist_id
    seen = {current}
    for _ in range(_MAX_ARTIST_MERGE_CHAIN_DEPTH):
        merged_into = await connection.scalar(
            _SELECT_ARTIST_MERGED_INTO_SQL, {"artist_id": current}
        )
        if merged_into is None:
            return current
        if merged_into in seen:
            raise DatabaseUnavailableError(
                f"Ciclo en merged_into_id siguiendo al artista {artist_id}: "
                f"{merged_into} ya estaba en la cadena."
            )
        seen.add(merged_into)
        current = merged_into
    raise DatabaseUnavailableError(
        f"La cadena de merged_into_id desde el artista {artist_id} no termina dentro de "
        f"{_MAX_ARTIST_MERGE_CHAIN_DEPTH} saltos; posible dato corrupto."
    )


async def resolve_live_artist_ids(
    connection: AsyncConnection, artist_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """`resolve_live_artist_id` para un lote: pedido -> vivo, con una consulta por nivel de salto.

    Las consultas dependen de la profundidad de las cadenas, no del número de ids.

    NO se comporta igual que la singular en el borde del techo: aquí `if not pending`
    se comprueba al empezar la vuelta, así que una cadena que termina justo en la
    última vuelta cae al `raise` con el resultado ya calculado. Techo efectivo:
    19 saltos en la singular y 18 en el lote. Se deja así a propósito (el tope sólo
    se alcanza con datos corruptos y el de pistas tiene la misma semántica);
    ver `docs/improvements.md` §53. El contrato firme es que una cadena
    claramente más larga que el techo lanza `DatabaseUnavailableError`.
    """
    current = {artist_id: artist_id for artist_id in artist_ids}
    seen = {artist_id: {artist_id} for artist_id in artist_ids}
    pending = set(current)
    for _ in range(_MAX_ARTIST_MERGE_CHAIN_DEPTH):
        if not pending:
            return current
        result = await connection.execute(
            _SELECT_ARTIST_MERGED_INTO_MANY_SQL,
            {"ids": list({current[origin] for origin in pending})},
        )
        merged_into = {row.id: row.merged_into_id for row in result}
        still_pending: set[uuid.UUID] = set()
        for origin in pending:
            next_id = merged_into.get(current[origin])
            if next_id is None:
                continue
            if next_id in seen[origin]:
                raise DatabaseUnavailableError(
                    f"Ciclo en merged_into_id siguiendo al artista {origin}: "
                    f"{next_id} ya estaba en la cadena."
                )
            seen[origin].add(next_id)
            current[origin] = next_id
            still_pending.add(origin)
        pending = still_pending
    raise DatabaseUnavailableError(
        f"Hay cadenas de artistas con merged_into_id que no terminan dentro de "
        f"{_MAX_ARTIST_MERGE_CHAIN_DEPTH} saltos; posible dato corrupto."
    )
