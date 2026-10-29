"""Único emisor de `NOTIFY melora_imports` (M20 S6, spec m20 §1.9).

`pg_notify` entrega al confirmar la transacción de `connection`: se llama dentro de la misma
que escribe el cambio, para no avisar de algo que luego se deshace. La carga son sólo dos ids,
`{"user_id", "import_id"}`: nunca un nombre ni nada de Spotify. `NOTIFY` no está autenticado,
así que el listener relee la importación filtrando por **ambos** ids antes de entregar nada.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

IMPORTS_CHANNEL: Final = "melora_imports"

_PAYLOAD_SQL = "json_build_object('user_id', pi.user_id, 'import_id', pi.id)::text"

_NOTIFY_ONE = text(
    f"SELECT pg_notify(:channel, {_PAYLOAD_SQL}) FROM playlist_import pi WHERE pi.id = :import_id"
)

# Las importaciones en curso que tienen una fila de este expediente; una ya terminada no
# vuelve a avisar por un expediente que se resuelve después (el cierre ya avisó).
_NOTIFY_OF_RESOLUTION = text(
    f"SELECT pg_notify(:channel, {_PAYLOAD_SQL}) FROM playlist_import pi "
    "WHERE pi.state = 'resolving' AND pi.playlist_id IN ("
    " SELECT i.playlist_id FROM playlist_item i WHERE i.resolution_id = :resolution_id)"
)

_NOTIFY_PAIRS = text(
    "SELECT pg_notify(:channel, json_build_object('user_id', p.user_id, 'import_id', p.import_id)::text) "
    "FROM unnest(CAST(:user_ids AS uuid[]), CAST(:import_ids AS uuid[])) AS p(user_id, import_id)"
)


async def notify_import_changed(connection: AsyncConnection, import_id: uuid.UUID) -> None:
    await connection.execute(_NOTIFY_ONE, {"channel": IMPORTS_CHANNEL, "import_id": import_id})


async def notify_imports_of_resolution(
    connection: AsyncConnection, resolution_id: uuid.UUID
) -> None:
    await connection.execute(
        _NOTIFY_OF_RESOLUTION, {"channel": IMPORTS_CHANNEL, "resolution_id": resolution_id}
    )


async def notify_import_pairs(
    connection: AsyncConnection, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]]
) -> None:
    """`(user_id, import_id)` de varias importaciones, p. ej. las de un `UPDATE ... RETURNING`."""
    unique = list(dict.fromkeys(pairs))
    if not unique:
        return
    await connection.execute(
        _NOTIFY_PAIRS,
        {
            "channel": IMPORTS_CHANNEL,
            "user_ids": [str(user_id) for user_id, _ in unique],
            "import_ids": [str(import_id) for _, import_id in unique],
        },
    )
