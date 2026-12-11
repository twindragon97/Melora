"""Reconciliación de likes con Last.fm: encola sólo la diferencia entre `track_like` y lo enviado.

El estado efectivo de un (usuario, pista) es la fila de la cola si la hay (la última intención del usuario) y,
si no, `lastfm_love_sent`. No llama a Last.fm: sólo encola, y el emisor de siempre envía.

Las dos sentencias usan `ON CONFLICT (user_id, track_id) DO NOTHING` y no el upsert de `love_enqueue`: una
intención ya encolada por el usuario gana siempre, también si cambia mientras corre la pasada.

Nada de lo que pasa por aquí se registra con nombres de artista o pista: son actividad privada.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

# `FOR KEY SHARE OF t` hace lo que `lock_live_track_id` en una sola sentencia: espera a un merge en curso y, en
# READ COMMITTED, vuelve a evaluar `merged_into_id IS NULL`, así que no se encola sobre una pista ya fusionada.
# Pista viva y nombres del mismo `JOIN` que `love_enqueue._SELECT_NAMES`. El vínculo cuenta en `linked` y en
# `auth_error`, como `love_enqueue._is_linked`.
_ENQUEUE_MISSING_LOVES = text(
    "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) "
    "SELECT liked.user_id, t.id, 'love', ar.name, t.title "
    "FROM track_like liked "
    "JOIN track t ON t.id = liked.track_id AND t.merged_into_id IS NULL "
    "JOIN artist ar ON ar.id = t.primary_artist_id "
    "WHERE EXISTS (SELECT 1 FROM lastfm_link link WHERE link.user_id = liked.user_id) "
    "AND NOT EXISTS (SELECT 1 FROM lastfm_love_queue queued "
    "WHERE queued.user_id = liked.user_id AND queued.track_id = t.id) "
    "AND NOT EXISTS (SELECT 1 FROM lastfm_love_sent sent "
    "WHERE sent.user_id = liked.user_id AND sent.track_id = t.id) "
    "FOR KEY SHARE OF t "
    "ON CONFLICT (user_id, track_id) DO NOTHING RETURNING user_id"
)
_ENQUEUE_MISSING_UNLOVES = text(
    "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) "
    "SELECT sent.user_id, sent.track_id, 'unlove', NULL, NULL "
    "FROM lastfm_love_sent sent "
    "JOIN track t ON t.id = sent.track_id AND t.merged_into_id IS NULL "
    "WHERE EXISTS (SELECT 1 FROM lastfm_link link WHERE link.user_id = sent.user_id) "
    "AND NOT EXISTS (SELECT 1 FROM track_like liked "
    "WHERE liked.user_id = sent.user_id AND liked.track_id = sent.track_id) "
    "AND NOT EXISTS (SELECT 1 FROM lastfm_love_queue queued "
    "WHERE queued.user_id = sent.user_id AND queued.track_id = sent.track_id) "
    "FOR KEY SHARE OF t "
    "ON CONFLICT (user_id, track_id) DO NOTHING RETURNING user_id"
)


@dataclass(frozen=True, slots=True)
class LoveReconcileCounts:
    users: int
    loves: int
    unloves: int


class LoveReconciler:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def reconcile(self) -> LoveReconcileCounts:
        """Una transacción con las dos sentencias; devuelve sólo recuentos."""
        async with self._engine.begin() as connection:
            love_rows = (await connection.execute(_ENQUEUE_MISSING_LOVES)).all()
            unlove_rows = (await connection.execute(_ENQUEUE_MISSING_UNLOVES)).all()
        users = {row.user_id for row in love_rows} | {row.user_id for row in unlove_rows}
        return LoveReconcileCounts(users=len(users), loves=len(love_rows), unloves=len(unlove_rows))
