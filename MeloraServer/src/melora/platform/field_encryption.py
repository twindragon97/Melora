"""Cifrado AEAD de campos guardados en la base (ADR-0033 §2, M21).

AES-256-GCM con la subclave del propósito (`Keyring.derive`). Dos funciones,
`encrypt_field` y `decrypt_field`, y nada más: sin caché de claves, sin
rotación, sin recifrado.

Formato guardado (congelado): `0x01 || nonce(12) || ciphertext+tag(16)`. El
primer byte es la versión del **formato**, no de la clave; la `key_version` va
en una columna propia junto al ciphertext, porque `read_versions_in_use` la
necesita leer con SQL.

AAD (congelada): `melora.field.v1|<tabla>|<columna>|<id de fila>|<key_version>`.
Mover un ciphertext a otra fila, columna o tabla, o reetiquetar su versión de
clave, hace fallar el descifrado. Por eso el id de la fila se conoce antes del
`INSERT`.

Qué ocurre con la clave: llavero ausente o clave distinta ya lo cubren
`load_keyring` y `keyring_check` al arrancar (D-91). Una `key_version` que el
llavero no tiene lanza `KeyringUnavailableError` (propaga sin tocar). Una clave
que existe pero no descifra, o un valor manipulado, lanza `FieldDecryptionError`:
no se reintenta ni se recupera.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from melora.platform.errors import MeloraError
from melora.platform.keyring import Keyring, KeyPurpose

# Versión del formato guardado. Congelada, como las etiquetas de `KeyPurpose`.
FORMAT_VERSION = 1
_FORMAT_VERSION_BYTE = bytes([FORMAT_VERSION])
NONCE_LENGTH_BYTES = 12
TAG_LENGTH_BYTES = 16
# Lo mínimo que mide un valor válido: versión + nonce + tag (texto en claro vacío).
_MIN_STORED_LENGTH_BYTES = len(_FORMAT_VERSION_BYTE) + NONCE_LENGTH_BYTES + TAG_LENGTH_BYTES

# Prefijo de la AAD. Congelado: cambiarlo deja indescifrable todo lo guardado.
_AAD_PREFIX = "melora.field.v1"
_AAD_SEPARATOR = "|"


@dataclass(frozen=True, slots=True)
class FieldRef:
    """Identidad de un campo cifrado: tabla, columna e id de la fila."""

    table: str
    column: str
    row_id: str

    def __post_init__(self) -> None:
        for component in (self.table, self.column, self.row_id):
            if not component or _AAD_SEPARATOR in component:
                # El separador en un componente haría la AAD ambigua: ("a|b", "c")
                # y ("a", "b|c") darían la misma cadena.
                raise ValueError("Cada componente de FieldRef debe ser no vacío y sin '|'.")


class FieldDecryptionError(MeloraError):
    """El valor guardado no se pudo descifrar: manipulado, movido o de otra clave.

    Es un fallo de integridad del servidor, no una revocación del usuario. El
    mensaje identifica el campo (tabla, columna, id, versión) para el log y
    **nunca** lleva bytes del valor ni texto en claro.
    """

    def __init__(self, field_ref: FieldRef, key_version: int) -> None:
        self.field_ref = field_ref
        self.key_version = key_version
        super().__init__(
            f"No se pudo descifrar {field_ref.table}.{field_ref.column} "
            f"(id {field_ref.row_id}, versión de clave {key_version})."
        )


def _additional_authenticated_data(field_ref: FieldRef, key_version: int) -> bytes:
    return _AAD_SEPARATOR.join(
        (_AAD_PREFIX, field_ref.table, field_ref.column, field_ref.row_id, str(key_version))
    ).encode("utf-8")


def encrypt_field(
    keyring: Keyring, purpose: KeyPurpose, field_ref: FieldRef, plaintext: bytes
) -> tuple[bytes, int]:
    """Cifra con la versión activa. Devuelve `(valor a guardar, key_version a guardar)`."""
    key_version = keyring.active_version
    key = keyring.derive(purpose, key_version=key_version)
    nonce = os.urandom(NONCE_LENGTH_BYTES)
    sealed = AESGCM(key).encrypt(
        nonce, plaintext, _additional_authenticated_data(field_ref, key_version)
    )
    return _FORMAT_VERSION_BYTE + nonce + sealed, key_version


def decrypt_field(
    keyring: Keyring,
    purpose: KeyPurpose,
    field_ref: FieldRef,
    stored_value: bytes,
    key_version: int,
) -> bytes:
    """Descifra con la `key_version` anotada al guardar.

    Raises:
        KeyringUnavailableError: el llavero no tiene esa versión.
        FieldDecryptionError: formato desconocido, valor manipulado, o AAD
            (tabla, columna, id, versión) distinta de la del cifrado.
    """
    key = keyring.derive(purpose, key_version=key_version)
    if len(stored_value) < _MIN_STORED_LENGTH_BYTES or stored_value[:1] != _FORMAT_VERSION_BYTE:
        raise FieldDecryptionError(field_ref, key_version)
    nonce = stored_value[1 : 1 + NONCE_LENGTH_BYTES]
    sealed = stored_value[1 + NONCE_LENGTH_BYTES :]
    try:
        return AESGCM(key).decrypt(
            nonce, sealed, _additional_authenticated_data(field_ref, key_version)
        )
    except InvalidTag:
        # `from None`: la causa no aporta nada y no debe arrastrar nada del valor.
        raise FieldDecryptionError(field_ref, key_version) from None
