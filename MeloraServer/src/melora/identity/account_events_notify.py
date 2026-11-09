"""Único emisor de `NOTIFY melora_account_events` (M24a-2 S5, ADR-0039 §7).

Emite `account.permissions_changed`, `account.status_changed` y `session.revoked`. `pg_notify` entrega al
confirmar la transacción de `connection`: se llama dentro de la misma que escribe el cambio, para no avisar
de algo que luego se deshace (mismo patrón que `lastfm/link_notify.py` y `library/playlist_import_notify.py`).

La carga es `{"user_id", "type", ...campos del evento}`: `user_id` sirve sólo para enrutar. Nunca lleva un
nombre, un correo ni un rol, porque `NOTIFY` no está autenticado; el cliente relee el estado real al recibirlo.

`session.revoked` emite **un aviso por sesión** (una sentencia con `unnest`), no un lote: cada carga mide
unos 200 bytes, muy por debajo del tope de 8000 de `pg_notify`, sin importar cuántas sesiones se cierren, y el
receptor (S6) cierra el stream de un `session_id` concreto sin tener que desempaquetar listas.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

ACCOUNT_EVENTS_CHANNEL: Final = "melora_account_events"

EVENT_PERMISSIONS_CHANGED: Final = "account.permissions_changed"
EVENT_STATUS_CHANGED: Final = "account.status_changed"
EVENT_SESSION_REVOKED: Final = "session.revoked"

#: Códigos de `session.revoked`; coinciden con el `revoke_reason` que se guarda en `session`.
SESSION_REVOKED_REASON_CODES: Final = frozenset(
    {
        "account_disabled",
        "account_deleted",
        "password_changed",
        "owner_transferred",
        "user_revoked",
        "user_revoked_others",
        "user_revoked_all",
    }
)

# La versión se lee de la fila ya actualizada en esta transacción: es la que el cliente verá en `/me/bootstrap`.
_NOTIFY_PERMISSIONS_CHANGED = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'user_id', u.id, 'type', CAST(:event_type AS text), 'permissions_version', u.permissions_version)::text) "
    "FROM app_user u WHERE u.id = :user_id"
)

_NOTIFY_STATUS_DISABLED = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'user_id', CAST(:user_id AS uuid), 'type', CAST(:event_type AS text), 'status', 'disabled')::text)"
)

_NOTIFY_SESSIONS_REVOKED = text(
    "SELECT pg_notify(:channel, json_build_object("
    "'user_id', CAST(:user_id AS uuid), 'type', CAST(:event_type AS text), "
    "'session_id', s.session_id, 'reason_code', CAST(:reason_code AS text))::text) "
    "FROM unnest(CAST(:session_ids AS uuid[])) AS s(session_id)"
)


async def notify_permissions_changed(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    await connection.execute(
        _NOTIFY_PERMISSIONS_CHANGED,
        {"channel": ACCOUNT_EVENTS_CHANNEL, "event_type": EVENT_PERMISSIONS_CHANGED, "user_id": user_id},
    )


async def notify_account_disabled(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    await connection.execute(
        _NOTIFY_STATUS_DISABLED,
        {"channel": ACCOUNT_EVENTS_CHANNEL, "event_type": EVENT_STATUS_CHANGED, "user_id": str(user_id)},
    )


async def notify_sessions_revoked(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    session_ids: Sequence[uuid.UUID],
    reason_code: str,
) -> None:
    """Un aviso por sesión realmente revocada; sin sesiones no se emite nada.

    Un motivo fuera del conjunto cerrado no se emite, pero tampoco lanza: se llama dentro de la
    transacción de la revocación y una excepción la desharía, dejando viva una sesión que debía cerrarse.
    El cliente se entera de todos modos en su siguiente petición; el aviso solo adelanta el cierre.
    """
    if reason_code not in SESSION_REVOKED_REASON_CODES:
        # Sin el valor: el motivo llega de código, pero un log no es sitio para texto libre.
        logger.error("account_events: motivo de revocación fuera del conjunto cerrado; aviso omitido")
        return
    if not session_ids:
        return
    await connection.execute(
        _NOTIFY_SESSIONS_REVOKED,
        {
            "channel": ACCOUNT_EVENTS_CHANNEL,
            "event_type": EVENT_SESSION_REVOKED,
            "user_id": str(user_id),
            "reason_code": reason_code,
            "session_ids": [str(session_id) for session_id in session_ids],
        },
    )
