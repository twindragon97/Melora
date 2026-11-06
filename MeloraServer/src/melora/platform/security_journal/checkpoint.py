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
import os
import secrets
from pathlib import Path

from melora.platform.keyring import KeyPurpose, Keyring

CHECKPOINT_FILE_NAME = "journal.checkpoint"
#: Formato del fichero `{v, key_version, last_generation, last_sha256, mac}`. El campo `v` no entra en el MAC.
CHECKPOINT_FORMAT_VERSION = 1
#: Congelada: si cambia, un checkpoint valido dejaria de verificar.
_MAC_LABEL = b"melora.security_journal.checkpoint.v1"
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


def checkpoint_mac(keyring: Keyring, last_generation: int, last_sha256: str, key_version: int) -> str:
    """MAC sobre `{last_generation, last_sha256, key_version}` con la subclave de esa version de clave."""
    message = json.dumps(
        {"key_version": key_version, "last_generation": last_generation, "last_sha256": last_sha256},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    key = keyring.derive(KeyPurpose.MISC, key_version=key_version)
    return hmac.new(key, _MAC_LABEL + b"\n" + message, hashlib.sha256).hexdigest()


def _current_generation(path: Path) -> int:
    """Generacion del checkpoint actual; 0 si no existe o no se entiende (un ilegible se reemplaza).

    Uno sin `key_version` o de otro `v` (formato anterior a B4) cuenta como ilegible: M25 no podria verificarlo.
    """
    try:
        stored = json.loads(path.read_bytes())
        if stored["v"] != CHECKPOINT_FORMAT_VERSION or not isinstance(stored["key_version"], int):
            return 0
        return int(stored["last_generation"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def write_checkpoint(path: Path, keyring: Keyring, last_generation: int, last_sha256: str) -> None:
    """Escritura atomica: temporal en el mismo directorio, `fsync` y `os.replace` sobre el destino.

    H2: nunca retrocede. Si el checkpoint actual es de una generacion mayor, no se escribe (defensa si dos
    procesos llegan en orden inverso; el orden normal ya lo da escribirlo bajo el bloqueo del diario).
    """
    if _current_generation(path) > last_generation:
        return
    key_version = keyring.active_version
    content = json.dumps(
        {
            "v": CHECKPOINT_FORMAT_VERSION,
            "key_version": key_version,
            "last_generation": last_generation,
            "last_sha256": last_sha256,
            "mac": checkpoint_mac(keyring, last_generation, last_sha256, key_version),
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
