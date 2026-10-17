"""Qué artista usa una pista nueva (M10 S23; ADR-0025 §3; D-206).

Id exacto primero, nunca el nombre. Con el id de YouTube Music se reutiliza el
artista de `artist_provider_ref`; sin id, o con un id que aún no conocemos, el
artista es nuevo. Dos artistas con el mismo nombre normalizado son dos artistas:
unirlos por nombre fusionaba homónimos, y lo no confirmado es un artista nuevo.

Todo ocurre en la transacción del llamador y sin E/S de red.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.errors import DatabaseUnavailableError

YOUTUBE_MUSIC_PROVIDER = "youtube_music"
_PROVIDER_DECLARED = "provider_declared"
_PENDING = "pending"

_SELECT_REF_SQL = text(
    "SELECT artist_id FROM artist_provider_ref "
    "WHERE provider = :provider AND external_id = :external_id"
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

    known = await _artist_of_channel(connection, youtube_music_id)
    if known is not None:
        return known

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
        return winner

    await connection.execute(
        _ENQUEUE_LOOKUP_SQL, {"channel_id": youtube_music_id, "status": _PENDING}
    )
    return artist_id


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
