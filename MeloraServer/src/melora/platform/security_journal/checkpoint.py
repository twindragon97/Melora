"""Checkpoint del diario de seguridad con MAC (D-90, spec m24a-users §1.3).

`{last_generation, last_sha256, mac}` en un fichero propio del volumen `keyring`. Aqui solo se ESCRIBE; su
validacion completa al arrancar es de M25.

La clave del MAC es la subclave de `MISC` con una etiqueta propia y congelada, como hace `check_value` del
llavero: asi no se anade un sexto proposito congelado a `KeyPurpose` (que `test_keyring` fija con vectores) y el
MAC queda separado del valor de control del llavero por la etiqueta. `api` nunca reescribe los ficheros de clave.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
from pathlib import Path

from melora.platform.keyring import KeyPurpose, Keyring

logger = logging.getLogger(__name__)

CHECKPOINT_FILE_NAME = "journal.checkpoint"
#: Formato `{v, instance_id, key_version, last_generation, last_sha256, mac}`. El campo `v` no entra en el MAC.
CHECKPOINT_FORMAT_VERSION = 1
#: Congelada: si cambia, un checkpoint valido dejaria de verificar.
_MAC_LABEL = b"melora.security_journal.checkpoint.v1"
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


def checkpoint_mac(
    keyring: Keyring, last_generation: int, last_sha256: str, key_version: int, instance_id: str
) -> str:
    """MAC sobre `{instance_id, key_version, last_generation, last_sha256}` con la subclave de esa version."""
    message = json.dumps(
        {
            "instance_id": instance_id,
            "key_version": key_version,
            "last_generation": last_generation,
            "last_sha256": last_sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    key = keyring.derive(KeyPurpose.MISC, key_version=key_version)
    return hmac.new(key, _MAC_LABEL + b"\n" + message, hashlib.sha256).hexdigest()


def _read_valid_checkpoint(path: Path, keyring: Keyring, instance_id: str) -> tuple[int, str] | None:
    """`(generacion, sha256)` del checkpoint actual si es legible Y su MAC verifica; si no, `None`.

    L-A/N1: antes bastaba con que el JSON se leyera, y un fichero con una generacion enorme y MAC basura
    bloqueaba para siempre los checkpoints legitimos. Cuenta como ilegible (y se reemplaza) el de otro `v`, el
    de una `key_version` que el llavero no tiene, el de otra instancia y el de MAC invalida.
    """
    try:
        stored = json.loads(path.read_bytes())
        key_version = stored["key_version"]
        if (
            stored["v"] != CHECKPOINT_FORMAT_VERSION
            or not isinstance(key_version, int)
            or isinstance(key_version, bool)
            or key_version not in keyring.versions
            or stored["instance_id"] != instance_id
        ):
            return None
        generation = stored["last_generation"]
        sha256 = stored["last_sha256"]
        if not isinstance(generation, int) or isinstance(generation, bool) or not isinstance(sha256, str):
            return None
        expected = checkpoint_mac(keyring, generation, sha256, key_version, instance_id)
        if not isinstance(stored["mac"], str) or not hmac.compare_digest(expected, stored["mac"]):
            return None
        return generation, sha256
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_checkpoint(
    path: Path, keyring: Keyring, last_generation: int, last_sha256: str, instance_id: str
) -> None:
    """Escritura atomica: temporal en el mismo directorio, `fsync` y `os.replace` sobre el destino.

    H2: nunca retrocede. Si el checkpoint actual es VALIDO y de una generacion mayor, no se escribe (defensa si
    dos procesos llegan en orden inverso; el orden normal ya lo da escribirlo bajo el bloqueo del diario).
    Si ya es el mismo, tampoco se reescribe: el vaciado periodico lo llama cada minuto aunque no anexe nada.
    """
    current = _read_valid_checkpoint(path, keyring, instance_id)
    if current is not None:
        if current[0] > last_generation:
            logger.warning("security_journal.checkpoint_ahead")
            return
        if current == (last_generation, last_sha256):
            return
    key_version = keyring.active_version
    content = json.dumps(
        {
            "v": CHECKPOINT_FORMAT_VERSION,
            "instance_id": instance_id,
            "key_version": key_version,
            "last_generation": last_generation,
            "last_sha256": last_sha256,
            "mac": checkpoint_mac(keyring, last_generation, last_sha256, key_version, instance_id),
        },
        sort_keys=True,
    )
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
