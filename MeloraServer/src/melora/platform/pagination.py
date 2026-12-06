"""Cursor opaco de paginación keyset por `(instante, id)`.

Lo comparten `playback` (`/me/history`) y `library` sin que `library` importe `playback`. El
formato es base64url de `"<microsegundos desde la época>|<uuid>"`.

El cursor no está firmado: un cursor manipulado sólo
puede desplazar la página dentro de los datos del propio usuario, porque la
consulta de cada listado filtra por `user_id`.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from datetime import UTC, datetime, timedelta

from melora.platform.errors import MeloraError

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MICROSECOND = timedelta(microseconds=1)
_CURSOR_MAX_LENGTH = 128
_CURSOR_PATTERN = re.compile(r"(?P<microseconds>[0-9]{1,20})\|(?P<id>[0-9a-f-]{36})")


class InvalidCursorError(MeloraError):
    """El cursor no es el que produjo `encode_cursor`. Entrada del cliente: 422."""


def encode_cursor(moment: datetime, row_id: uuid.UUID) -> str:
    microseconds = (moment - _EPOCH) // _ONE_MICROSECOND
    return base64.urlsafe_b64encode(f"{microseconds}|{row_id}".encode("ascii")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    if len(cursor) > _CURSOR_MAX_LENGTH:
        raise InvalidCursorError("El cursor de paginación es demasiado largo.")
    try:
        payload = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise InvalidCursorError("El cursor de paginación no es válido.") from exc
    match = _CURSOR_PATTERN.fullmatch(payload)
    if match is None:
        raise InvalidCursorError("El cursor de paginación no es válido.")
    try:
        moment = _EPOCH + timedelta(microseconds=int(match["microseconds"]))
        row_id = uuid.UUID(match["id"])
    except (ValueError, OverflowError) as exc:
        raise InvalidCursorError("El cursor de paginación no es válido.") from exc
    return moment, row_id
