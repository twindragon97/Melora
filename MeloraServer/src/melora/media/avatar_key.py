"""`file_key` de los avatares: formato, generacion y validacion (m24a-users §2.3, B8).

La clave es aleatoria (128 bits en 32 hexadecimales) y se valida con `is_valid_avatar_file_key` **antes** de
componer ninguna ruta de disco. Es la misma expresion que el CHECK de la migracion 0059.
"""

from __future__ import annotations

import re
import secrets
from typing import Final

AVATAR_FILE_KEY_PATTERN: Final = r"^[0-9a-f]{32}$"
_FILE_KEY_REGEX: Final = re.compile(AVATAR_FILE_KEY_PATTERN)
_FILE_KEY_RANDOM_BYTES: Final = 16


def new_avatar_file_key() -> str:
    return secrets.token_hex(_FILE_KEY_RANDOM_BYTES)


def is_valid_avatar_file_key(candidate: str) -> bool:
    # `$` de `re` acepta un salto de linea final; `fullmatch` no.
    return _FILE_KEY_REGEX.fullmatch(candidate) is not None
