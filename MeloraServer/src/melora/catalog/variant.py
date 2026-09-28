"""`VariantDescriptor` y `variant_key` (ADR-0001 §3, M6 §7 paso 3).

`variant_key` es parte **pública** del contrato de API (ADR-0011 §8) y la
clave de convergencia de las descargas (ADR-0001 §8, ADR-0011 §4a): dos
solicitudes de la misma variante tienen que converger en el mismo job para
siempre, así que **este valor no puede cambiar nunca** para la misma
variante, aunque cambie la implementación. Por eso cada decisión de aquí está
documentada de forma explícita en vez de dejarse como comportamiento
incidental del código.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from melora.catalog.normalization import normalize_v1

_FIELD_SEPARATOR = "|"

# ADR-0001 §3: `remaster_year = None` no puede desaparecer del hash sin más
# -- eso cambiaría el número de campos y podría colisionar con una variante
# distinta que sí trajera un año en otra posición del payload. Se renderiza
# como cadena vacía, nunca como el literal `"None"` ni `"null"`: son igual de
# arbitrarios pero menos evidentemente vacíos, y "cadena vacía cuando no hay
# valor" es ya la convención de `track.version_label` (migración `0006`).
# **Esta constante es parte del contrato y no se cambia jamás**, igual que el
# propio formato del hash.
_NO_REMASTER_YEAR = ""


@dataclass(frozen=True, slots=True)
class VariantDescriptor:
    """La variante de una grabación, tal y como la fija ADR-0001 §3.

    `is_official_audio` viaja en el descriptor -- se persiste junto a la
    pista y viaja en el contrato -- pero **no** participa en `variant_key`:
    ADR-0001 §3 lo llama explícitamente "preferencia, no identidad": la misma
    `Track` puede tener primero un asset no oficial y más tarde uno oficial
    sin que su variante cambie.
    """

    version_type: str
    explicitness: str
    version_label: str
    remaster_year: int | None
    is_official_audio: bool


def variant_key(descriptor: VariantDescriptor) -> str:
    """`sha1(version_type + "|" + normalize(version_label) + "|" + explicitness + "|" + remaster_year)`.

    Fórmula literal de ADR-0001 §3. `normalize` es **`normalize_v1`**, no
    `normalize_title`, y la diferencia es lo único importante de esta función:
    `normalize_title` apunta a la versión vigente del normalizador y **va a
    cambiar** en M11 (extracción de variante, separación de `feat.`, léxico
    negativo, `NORMALIZER_VERSION = 2`). Si esta clave siguiera a esa función,
    ese día cambiarían todas las claves ya emitidas para las etiquetas
    afectadas: la misma grabación tendría dos identidades de variante, dos
    jobs que no convergen, y ninguna prueba de M11 tendría motivo para mirar
    aquí. Apuntar a la versión congelada convierte esa garantía en estructura
    en vez de en un comentario.

    Se aplica al `version_label` porque es un fragmento de título ("kygo
    remix", "live at wembley 1985"), así que "Kygo Remix" y "kygo   remix"
    tienen que dar la misma clave.
    """
    remaster_year_field = (
        str(descriptor.remaster_year)
        if descriptor.remaster_year is not None
        else _NO_REMASTER_YEAR
    )
    payload = _FIELD_SEPARATOR.join(
        (
            descriptor.version_type,
            normalize_v1(descriptor.version_label),
            descriptor.explicitness,
            remaster_year_field,
        )
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()
