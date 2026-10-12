"""Decisión de `Range` / `If-Range` / `If-None-Match` de ADR-0008 §5.2.

Pura: recibe las cabeceras ya leídas como texto y el tamaño de la entidad, y
devuelve qué hay que responder. No conoce HTTP más allá de la gramática de
esas tres cabeceras, para poder probarse sin servidor.

Lo que **no** se implementa, por decisión del ADR:

- `multipart/byteranges`: un rango múltiple se responde con la entidad
  completa (RFC 9110 §14.2 lo permite: el servidor puede ignorar `Range`).
- `If-Range` con fecha: no se emite `Last-Modified`, así que no hay fecha que
  comparar. Una fecha cuenta como "no coincide" y se responde la entidad
  entera, que es siempre correcto (RFC 9110 §13.1.5).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_BYTES_PREFIX = "bytes="
#: 19 dígitos es más que suficiente para un entero de 64 bits; nada por encima
#: de eso puede ser un tamaño de fichero real. Limitarlo aquí evita que
#: `int()` reciba una cadena arbitrariamente larga (desde Python 3.10.7,
#: `int()` lanza `ValueError` pasados `sys.get_int_max_str_digits()` dígitos).
_RANGE_SPEC = re.compile(r"^(?P<first>\d{0,19})-(?P<last>\d{0,19})$")


class Delivery(StrEnum):
    FULL = "full"
    PARTIAL = "partial"
    NOT_MODIFIED = "not_modified"
    UNSATISFIABLE = "unsatisfiable"


@dataclass(frozen=True, slots=True)
class DeliveryDecision:
    delivery: Delivery
    #: Primer y último byte, ambos incluidos. Solo con `PARTIAL`; con `FULL` es todo el fichero.
    first_byte: int = 0
    last_byte: int = 0

    @property
    def length(self) -> int:
        """Solo tiene sentido con `FULL`/`PARTIAL`: las otras dos arman sus
        cabeceras aparte y nunca deberían leerlo. Con `first_byte=last_byte=0`
        por defecto daría `1`, un tamaño inventado; mejor fallar alto y claro.
        """
        if self.delivery not in (Delivery.FULL, Delivery.PARTIAL):
            raise ValueError(f"`length` no tiene sentido con delivery={self.delivery!r}")
        return self.last_byte - self.first_byte + 1


def decide_delivery(
    *,
    size: int,
    etag: str,
    range_header: str | None,
    if_range_header: str | None,
    if_none_match_header: str | None,
) -> DeliveryDecision:
    """Qué responder a un `GET`/`HEAD` sobre una entidad de `size` bytes con `etag`.

    `etag` va con comillas, tal cual se emite. El orden es el de RFC 9110
    §13.2.2: `If-None-Match` antes que `Range`.
    """
    if _if_none_match_matches(if_none_match_header, etag):
        return DeliveryDecision(Delivery.NOT_MODIFIED)

    full = DeliveryDecision(Delivery.FULL, 0, size - 1)
    if range_header is None:
        return full
    if if_range_header is not None and if_range_header.strip() != etag:
        return full

    requested = _parse_single_range(range_header)
    if requested is None:
        return full
    return _resolve(requested, size)


def _if_none_match_matches(header: str | None, etag: str) -> bool:
    """Comparación débil (RFC 9110 §13.1.2): el prefijo `W/` no cuenta."""
    if header is None:
        return False
    candidates = [candidate.strip() for candidate in header.split(",")]
    if "*" in candidates:
        return True
    return any(candidate.removeprefix("W/") == etag for candidate in candidates)


def _parse_single_range(header: str) -> tuple[int | None, int | None] | None:
    """`(primero, último)` de un único rango de bytes, o `None` si hay que ignorarlo.

    `None` cubre: otra unidad, sintaxis inválida, `último < primero` y rango
    múltiple. En todos los casos el servidor responde la entidad completa.
    """
    value = header.strip()
    if not value.lower().startswith(_BYTES_PREFIX):
        return None
    spec = value[len(_BYTES_PREFIX) :].strip()
    if "," in spec:
        return None
    match = _RANGE_SPEC.match(spec)
    if match is None:
        return None
    first_text, last_text = match.group("first"), match.group("last")
    if not first_text and not last_text:
        return None
    first = int(first_text) if first_text else None
    last = int(last_text) if last_text else None
    if first is not None and last is not None and last < first:
        return None
    return first, last


def _resolve(requested: tuple[int | None, int | None], size: int) -> DeliveryDecision:
    first, last = requested
    if first is None:
        # `bytes=-N`: los últimos N bytes. N mayor que el fichero lo da entero.
        assert last is not None
        if last == 0 or size == 0:
            return DeliveryDecision(Delivery.UNSATISFIABLE)
        return DeliveryDecision(Delivery.PARTIAL, max(size - last, 0), size - 1)
    if first >= size:
        return DeliveryDecision(Delivery.UNSATISFIABLE)
    end = size - 1 if last is None else min(last, size - 1)
    return DeliveryDecision(Delivery.PARTIAL, first, end)
