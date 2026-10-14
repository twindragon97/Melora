"""Validación del texto de una búsqueda en la frontera (M7, B1 e HIP-1).

La comparten `GET /api/v1/search`, `POST /api/v1/me/recent-searches` y el
almacén de recientes (como defensa). Una sola función para que las tres
rechacen lo mismo.

**Caracteres de control.** Se rechaza la categoría Unicode `Cc` (incluye NUL,
ESC, salto de línea y tabulador interiores) y `Cs` (sustitutos sueltos, que no
se codifican a UTF-8). PostgreSQL no admite `\x00` en un texto y, sin este
filtro, el error de la base se confundía con una caída (503 con reintento).
`Cf` **no** se rechaza: ZWJ y ZWNJ son parte legítima de secuencias de emoji y
de escrituras como la persa; rechazarlas rompería búsquedas reales.

**Tope de la forma normalizada.** NFKC puede ampliar mucho (`ﷺ` pasa de 1 a 18
caracteres), y la forma normalizada es `query_key`, que está en un índice único
de btree (filas de ~2700 bytes como máximo). El tope es de 1024 bytes UTF-8: un
texto normal de 200 caracteres ocupa entre 200 y 800, y 1024 deja un margen de
más de 2x frente al límite del índice incluso tras `immutable_unaccent`.

Nada de aquí cita el texto recibido.
"""

from __future__ import annotations

import unicodedata

from melora.catalog.normalization import normalize_v1

MAX_NORMALIZED_KEY_BYTES = 1024

_REJECTED_CATEGORIES = frozenset({"Cc", "Cs"})


def has_rejected_characters(text: str) -> bool:
    return any(unicodedata.category(char) in _REJECTED_CATEGORIES for char in text)


def is_acceptable_search_text(text: str) -> bool:
    """`True` si no lleva caracteres de control y su clave normalizada cabe en el tope."""
    if has_rejected_characters(text):
        return False
    return len(normalize_v1(text).encode("utf-8")) <= MAX_NORMALIZED_KEY_BYTES
