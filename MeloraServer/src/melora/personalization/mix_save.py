"""Guardar un mix como playlist (M23c S8, spec m23c-mixes.md §6). Recibe la conexión; el COMMIT es del llamador.

Una sola transacción copia los `mix_item` de la generación pedida (la que el usuario ve, no la vigente) como
`playlist_item`. La idempotencia vive en `playlist.save_request_key` (índice parcial único por usuario, que
incluye las borradas): la misma clave con el mismo mix y generación devuelve la misma playlist, con otro
contenido es un conflicto, y una clave nueva crea otra copia (D-322.5).

Nunca registra títulos ni nombres: son datos privados del usuario (pueden salir de señales de Last.fm).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Final

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.library.models import PlaylistSummary
from melora.library.playlist_store import (
    append_locked_item,
    count_live_playlists,
    lock_playlist_creation,
    read_summary,
)
from melora.library.rules import (
    MAX_PLAYLISTS_PER_USER,
    NAME_MAX_LENGTH,
    TextProblem,
    can_create_playlist,
    clean_name,
)
from melora.personalization.mix_publisher_store import default_title
from melora.platform.live_track import lock_live_track_ids

# Mes en inglés y abreviado, fijo: `strftime` depende del locale del proceso y D-322.6 lo pide en inglés.
_MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NAME_SEPARATOR: Final = " · "


class MixSaveStatus(Enum):
    CREATED = "created"  # 201
    REPLAYED = "replayed"  # 200: misma clave y mismo contenido
    # Mix inexistente o ajeno (indistinguibles), o reintento de una playlist ya borrada: 404.
    NOT_FOUND = "not_found"
    KEY_REUSED = "idempotency_key_reused"  # 409
    GENERATION_GONE = "mix_generation_gone"  # 409
    LIMIT_REACHED = "limit_reached"  # el código que ya usa crear playlist


@dataclass(frozen=True)
class MixSaveOutcome:
    status: MixSaveStatus
    playlist: PlaylistSummary | None = None


_GET_MIX = text("SELECT kind, slot, title, current_generation FROM mix WHERE id = :mix_id AND user_id = :user_id")
# Se copia la pista **viva** (`COALESCE(merged_into_id, id)`, spec m24d §4.2) y sólo su primera aparición: `mix_item`
# no se reescribe al fusionar, así que la lista puede llevar A y B a la vez, y aquí el duplicado se quedaría para
# siempre en la playlist. Un solo salto a propósito: 0071 comprime las cadenas (`test_chain_is_compressed_to_one_hop`);
# si apareciera `TrackAlias` (ADR-0001, no implementada) habría que revisar este sitio.
_GENERATION_TRACKS = text(
    "SELECT track_id FROM ("
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id, mi.position, "
    "row_number() OVER (PARTITION BY COALESCE(t.merged_into_id, t.id) ORDER BY mi.position) AS occurrence "
    "FROM mix_item mi JOIN track t ON t.id = mi.track_id "
    "WHERE mi.mix_id = :mix_id AND mi.generation = :generation"
    ") ranked WHERE occurrence = 1 ORDER BY position"
)
_FIND_BY_KEY = text(
    "SELECT id, save_request_mix_id, save_request_generation, deleted_at IS NOT NULL AS is_deleted "
    "FROM playlist WHERE user_id = :user_id AND save_request_key = :key"
)
_INSERT_SAVED_PLAYLIST = text(
    "INSERT INTO playlist (id, user_id, name, saved_from_mix_kind, saved_from_mix_title, "
    "save_request_key, save_request_mix_id, save_request_generation) "
    "VALUES (:id, :user_id, :name, :kind, :title, :key, :mix_id, :generation)"
)


def mix_title_or_default(title: str | None, kind: str, slot: int) -> str:
    """Las filas anteriores a 0051 aún sin republicar tienen `title` NULL."""
    if title is not None:
        return title
    try:
        return default_title(kind, slot)
    except KeyError:
        return kind.replace("_", " ").title()


def saved_playlist_name(title: str, local_date: date) -> str:
    """`«<título> · Nov 5»`; si no cabe, se recorta el título y se conserva la fecha."""
    suffix = f"{_NAME_SEPARATOR}{_MONTHS[local_date.month - 1]} {local_date.day}"
    room = NAME_MAX_LENGTH - len(suffix)
    return f"{title.strip()[:room].rstrip()}{suffix}"


def is_generation_gone(generation: int, current_generation: int, item_count: int) -> bool:
    """Una generación futura no existe, y una pasada sin filas ya la limpió el publicador.

    La vigente se copia aunque esté vacía (un mix recién creado que aún se llena).
    """
    if generation > current_generation:
        return True
    return item_count == 0 and generation != current_generation


def classify_existing_save(
    *,
    existing_mix_id: uuid.UUID,
    existing_generation: int,
    existing_is_deleted: bool,
    mix_id: uuid.UUID,
    generation: int,
) -> MixSaveStatus:
    """Qué hacer cuando la clave ya está usada: otro contenido manda sobre que esté borrada."""
    if (existing_mix_id, existing_generation) != (mix_id, generation):
        return MixSaveStatus.KEY_REUSED
    if existing_is_deleted:
        return MixSaveStatus.NOT_FOUND
    return MixSaveStatus.REPLAYED


async def _replay(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    key: uuid.UUID,
    mix_id: uuid.UUID,
    generation: int,
) -> MixSaveOutcome | None:
    row = (await connection.execute(_FIND_BY_KEY, {"user_id": user_id, "key": key})).first()
    if row is None:
        return None
    status = classify_existing_save(
        existing_mix_id=row.save_request_mix_id,
        existing_generation=row.save_request_generation,
        existing_is_deleted=row.is_deleted,
        mix_id=mix_id,
        generation=generation,
    )
    if status is not MixSaveStatus.REPLAYED:
        return MixSaveOutcome(status)
    return MixSaveOutcome(status, await read_summary(connection, user_id, row.id))


async def save_mix_as_playlist(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    mix_id: uuid.UUID,
    generation: int,
    local_date: date,
    save_request_key: uuid.UUID,
    *,
    max_playlists: int = MAX_PLAYLISTS_PER_USER,
) -> MixSaveOutcome:
    """Copia la `generation` del mix de `user_id` a una playlist nueva, o devuelve la de esa clave.

    `local_date` llega ya validada (±1 día, la ruta). Un mix trae como mucho 50 pistas, muy por debajo de
    `MAX_ITEMS_PER_PLAYLIST`, así que no hay tope de ítems que comprobar. Las pistas sin audio entran:
    la copia no lleva descargas ni vínculo vivo.
    """
    # El lock serializa las altas del usuario: dos reintentos con la misma clave van uno tras otro y el
    # segundo ve la playlist del primero. El choque con el índice, abajo, es la red de seguridad.
    await lock_playlist_creation(connection, user_id)
    # El reintento se resuelve antes de mirar el mix: el mix puede haber desaparecido (desalojo, caducidad,
    # purga al desvincular) con la playlist ya en la biblioteca. `_FIND_BY_KEY` filtra por usuario, así que
    # una clave ajena no encuentra nada y sigue al camino normal sin poder sondear.
    replayed = await _replay(connection, user_id, save_request_key, mix_id, generation)
    if replayed is not None:
        return replayed
    mix = (await connection.execute(_GET_MIX, {"mix_id": mix_id, "user_id": user_id})).first()
    if mix is None:
        return MixSaveOutcome(MixSaveStatus.NOT_FOUND)

    tracks = [
        track_id
        for (track_id,) in await connection.execute(
            _GENERATION_TRACKS, {"mix_id": mix_id, "generation": generation}
        )
    ]
    if is_generation_gone(generation, mix.current_generation, len(tracks)):
        return MixSaveOutcome(MixSaveStatus.GENERATION_GONE)
    if not can_create_playlist(await count_live_playlists(connection, user_id), max_playlists):
        return MixSaveOutcome(MixSaveStatus.LIMIT_REACHED)

    title = mix_title_or_default(mix.title, mix.kind, mix.slot)
    name = saved_playlist_name(title, local_date)
    if clean_name(name).problem is TextProblem.CONTROL_CHARACTER:
        title = mix_title_or_default(None, mix.kind, mix.slot)
        name = saved_playlist_name(title, local_date)
    playlist_id = uuid.uuid4()
    try:
        async with connection.begin_nested():
            await connection.execute(
                _INSERT_SAVED_PLAYLIST,
                {
                    "id": playlist_id,
                    "user_id": user_id,
                    "name": name,
                    "kind": mix.kind,
                    "title": title,
                    "key": save_request_key,
                    "mix_id": mix_id,
                    "generation": generation,
                },
            )
    except IntegrityError:
        raced = await _replay(connection, user_id, save_request_key, mix_id, generation)
        if raced is None:
            raise
        return raced
    # Una resolución por lote, ordenada por id: el orden de bloqueo no depende de las posiciones del mix.
    live_ids = await lock_live_track_ids(connection, tracks)
    for position, track_id in enumerate(tracks):
        await append_locked_item(connection, playlist_id, live_ids[track_id], position)
    return MixSaveOutcome(
        MixSaveStatus.CREATED, await read_summary(connection, user_id, playlist_id)
    )
