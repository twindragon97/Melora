"""Único emisor de `NOTIFY melora_personalization` (M23a S10, spec m23a-signals §2.1, DM-2).

`pg_notify` entrega al confirmar la transacción de `connection`: se llama dentro de la que escribe el
estado, para no avisar de algo que luego se deshace. La carga es `{user_id, state, reason_code}` y nada
más. `NOTIFY` no está autenticado: quien reenvíe esto (S13) debe releer el estado del usuario antes de
entregar nada.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

PERSONALIZATION_CHANNEL: Final = "melora_personalization"

_NOTIFY = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'user_id', CAST(:user_id AS text), 'state', CAST(:state AS text), 'reason_code', CAST(:reason_code AS text))::text)"
)


async def notify_status_changed(connection: AsyncConnection, user_id: uuid.UUID, state: str, reason_code: str) -> None:
    await connection.execute(
        _NOTIFY,
        {"channel": PERSONALIZATION_CHANNEL, "user_id": str(user_id), "state": state, "reason_code": reason_code},
    )
