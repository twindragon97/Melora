"""Único emisor de `NOTIFY melora_loved_sync` (M22b S7-4, spec m22b-s7-runner §6).

Camino worker => api del evento `lastfm.loved_sync.changed`. La carga son sólo `{"user_id"}`
(NOTIFY no está autenticado): el `state` de la tarjeta no viaja, lo calcula el listener al releer
y lo entrega sólo al dueño.

Desviación [propia] de M20 (`playlist_import_notify` avisa dentro de la transacción que escribe):
aquí se avisa **después** del commit, en una transacción corta propia, porque los métodos de los
stores de loved abren cada uno la suya y no hay una transacción común donde meter el aviso. Así
nunca se avisa de algo que se deshizo; si el proceso cae entre el commit y el aviso, el aviso se
pierde y, si lo que cae es la escucha del servidor, `on_reconnect` emite `account.link_changed` nulo
y el cliente relee la tarjeta.

Lo llaman cuatro sitios, en dos procesos, y cada uno trata el fallo por su cuenta (la función lo
propaga). En el proceso `api`: el runner (`LovedSyncRunner._notify_if_changed`: log del tipo y no
cuenta el aviso), `LovedPickFollowUp.after_choice` (captura y registra el tipo; nunca lanza) y
«Sync now» (`LastFmLinkService._announce_loved_sync_changed`: best-effort, no deshace el 202). En el
proceso `worker`: `SignalReader` (`on_loved_read`, cableado en `worker/main.py`), que avisa tras
una lectura de loved aplicada, con éxito o con error anotado, y nunca si la escritura se descartó
por cambio de vínculo. La carga no está autenticada (sólo `user_id`), así que la frontera de
confianza es la misma para los dos procesos: el listener relee el estado y lo entrega sólo al dueño.
"""

from __future__ import annotations

import json
import uuid
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

LOVED_SYNC_CHANNEL: Final = "melora_loved_sync"

_NOTIFY = text("SELECT pg_notify(:channel, :payload)")


async def notify_loved_sync_changed(engine: AsyncEngine, user_id: uuid.UUID) -> None:
    """Avisa de que la sincronización de loved de `user_id` cambió; el cambio ya está confirmado.

    Un fallo se propaga: quien llama lo trata (ver el docstring del módulo).
    """
    payload = json.dumps({"user_id": str(user_id)}, separators=(",", ":"))
    async with engine.begin() as connection:
        await connection.execute(_NOTIFY, {"channel": LOVED_SYNC_CHANNEL, "payload": payload})
