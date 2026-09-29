"""Normalización determinista de `title`/`name` (M6 §7 paso 3, m6-catalog.md §2.2).

Implementa **solo** el paso 1 y el paso 5 de ADR-0001 §4: Unicode NFKC,
minúsculas, colapso de espacios, comillas y guiones unificados. Se guarda
junto a `NORMALIZER_VERSION = 1`.

**Deliberadamente ausente de este módulo** -- y de M6 entero -- el resto de
ADR-0001 §4: extracción de variante entre `()`/`[]`, separación de
`feat.`/`ft.`/`con`, el léxico negativo y `title_tokens`. Eso es matching
(M11), y su llegada **subirá `NORMALIZER_VERSION`**, que es exactamente para
lo que ese campo existe (m6-catalog.md §2.2: "media normalización repartida
en dos módulos sería la forma más rápida de acabar con dos implementaciones
divergentes"). Mientras esa versión no suba, todo consumidor puede asumir que
esta es la normalización completa aplicada a una fila.
"""

from __future__ import annotations

import re
import unicodedata

#: Versión de la normalización aplicada a `title_normalized`/`name_normalized`
#: (M6 §2.2). Sube cuando el algoritmo cambia -- nunca in situ sobre un valor
#: ya persistido -- para que una fila vieja y una fila nueva no se comparen
#: como si hubieran pasado por la misma regla.
NORMALIZER_VERSION = 1

# `\s` de Python (con `re.UNICODE`, activo por defecto en `str`) ya cubre
# espacio, tabulador, salto de línea y los espacios Unicode no ASCII (p. ej.
# el espacio de no separación NBSP tras el NFKC de abajo, que lo convierte en
# un espacio normal antes de llegar aquí).
_WHITESPACE_RUN = re.compile(r"\s+")

# Comillas tipográficas -> comilla recta. No se distingue apertura/cierre ni
# simple/doble: para una clave de normalización lo único que importa es que
# dos grafías de "la misma comilla" colapsen al mismo carácter.
_QUOTE_TRANSLATION = str.maketrans(
    {
        "‘": "'",  # ' comilla simple de apertura
        "’": "'",  # ' comilla simple de cierre / apóstrofo tipográfico
        "‚": "'",  # ‚
        "‛": "'",  # ‛
        "“": '"',  # " comilla doble de apertura
        "”": '"',  # " comilla doble de cierre
        "„": '"',  # „
        "«": '"',  # « comillas angulares
        "»": '"',  # »
        "`": "'",
        "´": "'",  # ´ acento agudo usado como comilla
    }
)

# Guiones y rayas -> guion ASCII. Cubre en/em dash y los guiones Unicode que
# un título pegado desde un editor de texto suele traer.
_DASH_TRANSLATION = str.maketrans(
    {
        "‐": "-",  # ‐ guion Unicode
        "‑": "-",  # ‑ guion sin separación
        "‒": "-",  # ‒ raya numérica
        "–": "-",  # – en dash
        "—": "-",  # — em dash
        "―": "-",  # ― raya horizontal
        "−": "-",  # − signo menos
    }
)


def normalize_v1(value: str) -> str:
    """La normalización de la **versión 1**, congelada para siempre.

    Existe separada de `normalize_title`/`normalize_name` por un motivo
    concreto: `variant_key` (ADR-0001 §3) aplica `normalize` a
    `version_label`, y `variant_key` **no puede cambiar nunca** -- es la clave
    de convergencia de las descargas (ADR-0011 §8). Si `variant_key` llamara a
    `normalize_title`, el día que M11 le añada la extracción de variante y la
    separación de `feat.` **cambiarían todas las claves ya emitidas**: la misma
    grabación pasaría a tener dos identidades de variante y dos jobs que no
    convergen, en silencio y sin que ninguna prueba de M11 tuviera motivo para
    mirar aquí.

    Por eso esta función es un punto fijo y no un alias. M11 añadirá
    `normalize_v2` y moverá `normalize_title`/`normalize_name` a ella; esta se
    queda intacta, y `variant_key` seguirá apuntando a ella para siempre.

    El paso 1 + paso 5 de ADR-0001 §4, en ese orden.

    NFKC antes que nada: compone tildes descompuestas (`e` + combining
    acute -> `é`) y pliega variantes de compatibilidad (dígitos/letras de
    ancho completo, ligaduras) a su forma canónica, para que dos grafías
    Unicode de "el mismo carácter" produzcan la misma clave. Comillas y
    guiones se unifican después, porque NFKC no los toca (no son
    equivalencias de compatibilidad, son símbolos distintos a propósito). El
    colapso de espacios va al final porque unificar comillas/guiones nunca
    introduce espacio nuevo, pero conviene no asumirlo silenciosamente.
    """
    # Las comillas y los guiones se unifican **a los dos lados** de NFKC, y no
    # es precaución: NFKC hace las dos cosas, comprobado sobre todo Unicode.
    #
    # - **Consume** caracteres que la tabla traduce: `U+00B4` (acento agudo
    #   usado como apóstrofo) se descompone en espacio + acento combinante, así
    #   que con la traducción solo después, esa entrada de la tabla era código
    #   muerto y `´live´` acababa como `́live ́` en vez de `'live'`.
    # - **Produce** caracteres que la tabla traduce, desde 8 puntos de código:
    #   `U+FE31` y `U+FE58` dan em dash, `U+FE32` en dash, `U+207B`/`U+208B`
    #   el signo menos, y `U+1FEF`/`U+FF40` el acento grave. Con la traducción
    #   solo antes, esos se quedaban sin unificar.
    #
    # Una sola pasada deja un hueco en una dirección o en la otra. Las dos
    # pasadas son idempotentes entre sí (traducen a ASCII, que NFKC no toca).
    normalized = value.translate(_QUOTE_TRANSLATION).translate(_DASH_TRANSLATION)
    normalized = unicodedata.normalize("NFKC", normalized)
    normalized = normalized.translate(_QUOTE_TRANSLATION)
    normalized = normalized.translate(_DASH_TRANSLATION)
    # `casefold`, no `lower`: es el plegado de caja para *comparar*, y es lo
    # que usa el baseline al que ADR-0001 §4 se compara explícitamente
    # (`matching-baseline.md` §2.1). La diferencia es real y no cosmética --
    # `lower("Straße")` deja la eñe alemana intacta y `casefold` la convierte
    # en `"strasse"`, que es lo que hace que las dos grafías del mismo título
    # produzcan la misma clave. Se decide **ahora**, antes de que exista una
    # sola fila: dentro de `variant_key` este detalle queda congelado.
    normalized = normalized.casefold()
    normalized = _WHITESPACE_RUN.sub(" ", normalized).strip()
    return normalized


def normalize_title(title: str) -> str:
    """`track.title_normalized` / `album.title_normalized` (M6 §2.2).

    Apunta a la versión **vigente** del normalizador, hoy `normalize_v1`.
    Cuando M11 suba `NORMALIZER_VERSION`, esta función pasa a la nueva versión
    y las filas se renormalizan; `normalize_v1` no se toca (ver su docstring).
    """
    return normalize_v1(title)


def normalize_name(name: str) -> str:
    """`artist.name_normalized` (M6 §2.2).

    Función separada de `normalize_title`, aunque hoy hagan lo mismo: ADR-0001
    §4 paso 6 ya anticipa reglas propias de artista (separadores `&`/`and`/
    `,`/`x`, alias) que M6 no implementa pero que M11 añadirá aquí y no en
    `normalize_title`. Fusionarlas ahora ahorraría una línea y obligaría a
    separarlas otra vez en cuanto una de las dos ganara una regla que la otra
    no tiene.
    """
    return normalize_v1(name)
