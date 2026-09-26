"""Primitivas del refresh token opaco: forma, generación y hash (M4 §4.1).

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí, y
**nada de `melora.identity.login` ni `melora.identity.refresh`** a propósito.

Vive en su propio módulo, separado de `identity/refresh.py` (donde vivían
estas cuatro funciones hasta que el login empezó a necesitarlas), porque
`identity/refresh.py` ya importa de `identity/login.py`
(`generate_access_token`, `hash_access_token`): si el login importara estas
primitivas directamente de `identity/refresh.py`, `login -> refresh -> login`
sería un ciclo de importación. `identity/refresh.py` sigue reexportando estos
cuatro nombres (mismo `__all__` que antes) para que nada que ya los importe
de ahí -- el resto del código de producción y toda la suite de pruebas de
M4, paso 4 -- tenga que cambiar una sola línea.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from uuid import UUID

# 256 bits de entropía (§4.1), igual que el access token opaco de M3.
_REFRESH_SECRET_ENTROPY_BYTES = 32

__all__ = [
    "build_refresh_token",
    "generate_refresh_secret",
    "hash_refresh_token",
    "refresh_token_session_prefix",
]


def generate_refresh_secret() -> str:
    """256 bits de un CSPRNG, base64url sin relleno (43 caracteres), igual
    forma que `identity.login.generate_access_token` (§4.1).
    """
    raw = secrets.token_bytes(_REFRESH_SECRET_ENTROPY_BYTES)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def build_refresh_token(session_id: UUID, secret: str) -> str:
    """`"<session_id sin guiones>.<secreto>"` (§4.1)."""
    return f"{session_id.hex}.{secret}"


def hash_refresh_token(token: str) -> bytes:
    """SHA-256 de la **cadena completa** presentada: es lo único que persiste
    `refresh_token.token_hash` (§4.1). Manipular el prefijo produce un hash
    que no existe -- el prefijo no es la credencial, solo su clave de conteo.

    UTF-8 y no ASCII: un token legítimo solo tiene caracteres ASCII y su
    digest es idéntico con los dos códecs, pero lo que llega aquí es una
    cadena arbitraria de quien llama. Con `ascii`, un solo carácter fuera
    del rango levantaba `UnicodeEncodeError` -- que nadie captura -- y
    convertía un token mal formado en un `500`. Hallazgo de la revisión de
    M4, reproducido contra el servidor real.
    """
    return hashlib.sha256(token.encode("utf-8")).digest()


def refresh_token_session_prefix(token: str) -> str:
    """El prefijo antes del primer `.`, tal cual llega, sin validar forma.

    Solo sirve de clave del límite de 60/min por sesión (§7.2): un
    `session_id` no es un secreto (el cliente ya lo recibe en la respuesta
    del login), así que exponerlo como clave de un contador en memoria no
    divulga nada. Un token sin `.` (malformado) usa la cadena entera como
    clave -- sigue sin autenticar nada, solo agrupa mal a un cliente roto.
    """
    prefix, _, _ = token.partition(".")
    return prefix
