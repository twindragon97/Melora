"""Id virtual de caratula (M27, D-252, spec m27-backfill-live.md 2.3, C1).

Una entidad sin caratula se sirve con un id virtual `V` que no apunta a ninguna
fila de `artwork`; cuando el relleno consigue la imagen, `V` pasa a ser alias de
la real. `V` es un HMAC, asi que no se puede enumerar ni deducir de la entidad
sin la clave del servidor.

La clave `K` sale de la subclave `MEDIA` del llavero (la de los tickets) con una
etiqueta fija: no es un secreto nuevo ni un `KeyPurpose` nuevo (los cinco los
fija ADR-0006 10). Ni la subclave ni `K` se guardan ni se registran.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.media.artwork_notify import notify_artwork_changed
from melora.platform.keyring import Keyring, KeyPurpose

#: **Congelada**: cambiarla cambia todos los `V` ya servidos.
_VIRTUAL_KEY_LABEL = b"melora.artwork.virtual.v1"

_VIRTUAL_UUID_VERSION = 8
_UUID_VERSION_BYTE = 6
_UUID_VARIANT_BYTE = 8
_UUID_BYTES = 16


class VirtualArtworkKind(StrEnum):
    """Tipos de entidad que pueden recibir un `V`. Los valores estan congelados.

    `saved_external_album` esta **retirado** (la tabla desaparece, D-265/D-268): ya no se
    acuñan `V` de ese tipo y el valor no debe reutilizarse. Los `V` ya emitidos son opacos
    (HMAC) y se resuelven por su fila de `artwork`, sin consultar el tipo.
    """

    TRACK = "track"
    ALBUM = "album"
    ARTIST = "artist"
    FOLLOWED_EXTERNAL_ARTIST = "followed_external_artist"


def virtual_artwork_id(
    keyring: Keyring, kind: VirtualArtworkKind, entity_id: uuid.UUID
) -> uuid.UUID:
    """El `V` de una entidad, con la version **activa** del llavero.

    `entity_id` es la clave primaria de la fila, nunca un `browse_id` (que es
    compartido entre usuarios); pedir un `UUID` lo hace incomodo de violar.
    """
    if not isinstance(entity_id, uuid.UUID):
        raise TypeError("entity_id debe ser la clave primaria (UUID) de la fila")
    kind = VirtualArtworkKind(kind)
    virtual_key = hmac.new(
        keyring.derive(KeyPurpose.MEDIA), _VIRTUAL_KEY_LABEL, hashlib.sha256
    ).digest()
    mac = hmac.new(virtual_key, f"{kind.value}:{entity_id}".encode("ascii"), hashlib.sha256)
    raw = bytearray(mac.digest()[:_UUID_BYTES])
    raw[_UUID_VERSION_BYTE] = (raw[_UUID_VERSION_BYTE] & 0x0F) | (_VIRTUAL_UUID_VERSION << 4)
    raw[_UUID_VARIANT_BYTE] = (raw[_UUID_VARIANT_BYTE] & 0x3F) | 0x80
    return uuid.UUID(bytes=bytes(raw))


def is_virtual_artwork_id(artwork_id: uuid.UUID) -> bool:
    """Un id real de `artwork` es v4; `version == 8` identifica un virtual."""
    return artwork_id.version == _VIRTUAL_UUID_VERSION


def is_unserved_virtual(artwork_id: uuid.UUID, state: str) -> bool:
    """Un `V` cuyo estado resuelto no es `available` no lleva URL ni ticket (H1 + C2)."""
    return is_virtual_artwork_id(artwork_id) and state != "available"


# `COALESCE` y `FOR SHARE` respetan "un alias nunca es destino de otro alias": `R` puede
# ser a su vez un alias que el colapso acaba de crear, y se apunta a su superviviente.
_ATTACH_ALIAS_SQL = text(
    "INSERT INTO artwork (id, kind, merged_into_id) "
    "SELECT :virtual_id, r.kind, COALESCE(r.merged_into_id, r.id) "
    "FROM artwork r WHERE r.id = :artwork_id "
    "FOR SHARE "
    "ON CONFLICT (id) DO NOTHING "
    "RETURNING id"
)


async def attach_virtual_alias(
    connection: AsyncConnection,
    keyring: Keyring,
    kind: VirtualArtworkKind,
    entity_id: uuid.UUID,
    artwork_id: uuid.UUID,
) -> None:
    """Convierte el `V` de la entidad en alias de `artwork_id` y avisa (spec 2.3, Alias).

    Va en la misma transaccion que el relleno de la entidad: `pg_notify` entrega al
    confirmarla, asi que nadie recibe el aviso de un alias que luego se deshace.
    """
    virtual_id = virtual_artwork_id(keyring, kind, entity_id)
    inserted = await connection.execute(
        _ATTACH_ALIAS_SQL, {"virtual_id": virtual_id, "artwork_id": artwork_id}
    )
    if inserted.first() is not None:
        await notify_artwork_changed(connection, [virtual_id])
