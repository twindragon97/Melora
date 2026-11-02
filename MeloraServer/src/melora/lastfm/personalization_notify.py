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


#: Aviso de que los mixes del usuario cambiaron (M23b S11b, DM-23). Canal aparte de `melora_personalization`.
PERSONALIZATION_MIXES_CHANNEL: Final = "melora_personalization_mixes"
SCOPE_MIXES: Final = "mixes"
SCOPE_ALL: Final = "all"
INVALIDATION_SCOPES: Final = frozenset({SCOPE_MIXES, SCOPE_ALL})

# La lista de `mix_ids` no viaja: quien reenvía la relee de la base (la carga no está autenticada).
_NOTIFY_MIXES = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'user_id', CAST(:user_id AS text), 'scope', CAST(:scope AS text))::text)"
)


async def notify_mixes_invalidated(connection: AsyncConnection, user_id: uuid.UUID, scope: str = SCOPE_MIXES) -> None:
    """Emite `{user_id, scope}` dentro de la transacción que escribió los mixes."""
    if scope not in INVALIDATION_SCOPES:
        raise ValueError("scope de invalidación desconocido")
    await connection.execute(
        _NOTIFY_MIXES,
        {"channel": PERSONALIZATION_MIXES_CHANNEL, "user_id": str(user_id), "scope": scope},
    )


async def notify_status_changed(connection: AsyncConnection, user_id: uuid.UUID, state: str, reason_code: str) -> None:
    await connection.execute(
        _NOTIFY,
        {"channel": PERSONALIZATION_CHANNEL, "user_id": str(user_id), "state": state, "reason_code": reason_code},
    )
