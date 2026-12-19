"""Único camino que escribe el estado publicado de la personalización.

`publish_state` recalcula `(state, reason_code)` desde el estado del motor, el vínculo y si hay un mix
publicado, lo escribe si cambió y emite el `NOTIFY` dentro de la misma transacción del que llama
(`pg_notify` entrega al confirmar). Lo llaman el evaluador y el publicador de mixes: `ready` se publica en la
transacción que publica el primer mix, nunca al cruzar el umbral.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.lastfm.personalization_notify import notify_status_changed
from melora.lastfm.readiness_inputs import published_pair_changed
from melora.lastfm.readiness_policy import publish

# `current_generation = 0` no tiene ítems, así que el JOIN por generación cubre «aún sin publicar».
_SELECT_HAS_MIX = text(
    "SELECT EXISTS (SELECT 1 FROM mix JOIN mix_item ON mix_item.mix_id = mix.id "
    "AND mix_item.generation = mix.current_generation WHERE mix.user_id = :user_id)"
)
_SELECT_LINK_STATUS = text("SELECT status FROM lastfm_link WHERE user_id = :user_id")
_LOCK_PUBLISHED = text(
    "SELECT engine_state, published_state, reason_code FROM personalization_readiness "
    "WHERE user_id = :user_id FOR UPDATE"
)
_WRITE_PUBLISHED = text(
    "UPDATE personalization_readiness SET published_state = :state, reason_code = :reason_code "
    "WHERE user_id = :user_id"
)


async def has_published_mix(connection: AsyncConnection, user_id: UUID) -> bool:
    return (await connection.execute(_SELECT_HAS_MIX, {"user_id": user_id})).scalar_one()


async def publish_state(connection: AsyncConnection, user_id: UUID) -> tuple[str, str] | None:
    """Devuelve el par nuevo si cambió; `None` si no cambió, sin fila o con un vínculo que no es `linked`.

    Con el vínculo en `auth_error` conserva lo publicado. Sin vínculo (nunca lo hubo o se desvinculó) se publica
    igual: la personalización no depende de Last.fm.
    """
    params = {"user_id": user_id}
    if (await connection.execute(_SELECT_LINK_STATUS, params)).scalar_one_or_none() not in (None, "linked"):
        return None
    row = (await connection.execute(_LOCK_PUBLISHED, params)).mappings().first()
    if row is None:
        return None
    pair = publish(row["engine_state"], await has_published_mix(connection, user_id))
    if not published_pair_changed((row["published_state"], row["reason_code"]), pair):
        return None
    await connection.execute(_WRITE_PUBLISHED, {**params, "state": pair[0], "reason_code": pair[1]})
    await notify_status_changed(connection, user_id, *pair)
    return pair
