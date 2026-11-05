"""Vocabulario de géneros del Genre mix (M23c §4.3, S4). Módulo puro: sin base de datos, red ni estrategia.

Entrada: una etiqueta de Last.fm. Salida: su forma canónica de género, o `None` si no es un género.
Los umbrales (mínimo de artistas, Jaccard) son de la estrategia (S5) y no están aquí.

Orden del filtro (§4.3): normalizar y resolver alias, excluir por categoría, exigir una cabeza de género.

Decisiones donde la spec no basta (medidas contra INV §6):

- **País y gentilicio se excluyen sólo si son la etiqueta entera.** «finnish metal» y «Swedish Metal» *son* género
  (el owner las tiene entre las 42 de género) y llevan la cabeza `metal`; «finnish», «sweden» o «germany» a secas no
  tienen cabeza y además están en la lista. Excluir por palabra suelta tiraría las dos primeras.
- **«Progressive» a secas se descarta** (sin cabeza, lo dice la spec). «Progressive rock/metal» pasan por `rock`/`metal`.
- **«Gothic» a secas pasa**: `gothic` está en la lista de cabezas de §4.3, y es un género en sí mismo.
- **«Female fronted metal» se excluye** por `fronted`/`female` (voz y formación), aunque lleve la cabeza `metal`: la
  exclusión va antes que la cabeza.
- **«dance»** no lleva ninguna cabeza de la lista y es género medido en INV §6, así que va en la tabla de alias
  (alias de sí mismo), que §4.3 admite como alternativa a la cabeza.
- Cabezas cortas y ambiguas (`emo`, `ska`, `soul`, `rap`, `house`, `country`) casan como palabra entera: «demo» o
  «trap house party» no deben pasar por contener `emo`. `pop` casa como palabra o final de palabra («synthpop»). El
  resto casa como subcadena porque los géneros se pegan: «metalcore», «trancecore», «electronicore», «synthwave».
"""

import re
from typing import NewType

from melora.catalog.normalization import normalize_name

GenreKey = NewType("GenreKey", str)

_SEPARATOR_RUN = re.compile(r"[\s\-]+")

# Variantes que la normalización no une -> forma canónica (ya en forma de `canonical_tag`).
GENRE_ALIASES: dict[str, str] = {
    "neue deutsche haerte": "neue deutsche härte",
    "rock n roll": "rock and roll",
    "rock 'n' roll": "rock and roll",
    "rock n' roll": "rock and roll",
    "rock & roll": "rock and roll",
    "rock'n'roll": "rock and roll",
    "rocknroll": "rock and roll",
    "rnb": "r&b",
    "r and b": "r&b",
    "rhythm and blues": "r&b",
    "hiphop": "hip hop",
    "drum n bass": "drum and bass",
    "drum & bass": "drum and bass",
    "drum'n'bass": "drum and bass",
    "dnb": "drum and bass",
    "dance": "dance",
}

# Grafía de título fijada por forma canónica; el resto se capitaliza por palabra.
FIXED_DISPLAY_NAMES: dict[str, str] = {
    "r&b": "R&B",
    "neue deutsche härte": "Neue Deutsche Härte",
    "rock and roll": "Rock and Roll",
    "drum and bass": "Drum and Bass",
}

# Exclusión por país y gentilicio: sólo si la etiqueta entera es una de estas.
EXCLUDED_PLACE_TAGS: frozenset[str] = frozenset(
    {
        "german", "germany", "swedish", "sweden", "finnish", "finland", "australian", "australia",
        "scottish", "scotland", "british", "uk", "united kingdom", "england", "english", "switzerland",
        "swiss", "american", "usa", "united states", "french", "france", "italian", "italy", "norwegian",
        "norway", "danish", "denmark", "dutch", "netherlands", "japanese", "japan", "canadian", "canada",
        "brazilian", "brazil", "spanish", "spain", "polish", "poland", "russian", "russia", "irish", "ireland",
        "austrian", "austria", "greek", "greece",
    }
)  # fmt: skip

# Exclusión por patrón: década y año, voz y formación, uso o personal, ánimo.
EXCLUDED_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"^\d0s$",
        r"^\d{4}s$",
        r"^\d{4}$",
        r"fronted",
        r"\b(?:male|female)\b",
        r"vocal",
        r"singer",
        r"seen live",
        r"favou?rite",
        r"\bbest\b",
        r"awesome",
        r"rickroll",
        r"\blove",
        r"^my ",
        r"\b(?:chill|relax)",
        r"\b(?:sad|happy|party)\b",
    )
)

# Cabezas de género de §4.3. Tres formas de casar, ver el docstring del módulo.
SUBSTRING_HEADS: tuple[str, ...] = (
    "metal", "rock", "punk", "core", "jazz", "blues", "folk", "funk", "electronic", "techno", "trance",
    "ambient", "industrial", "gothic", "grunge", "indie", "classical", "reggae", "disco", "wave", "dubstep",
)  # fmt: skip
WORD_HEADS: tuple[str, ...] = (
    "soul", "hip hop", "rap", "house", "r&b", "emo", "ska", "country", "drum and bass",
)  # fmt: skip
SUFFIX_HEADS: tuple[str, ...] = ("pop",)

_ALNUM = r"[a-z0-9]"
_HEAD_PATTERN = re.compile(
    "|".join(
        [re.escape(head) for head in SUBSTRING_HEADS]
        + [rf"(?<!{_ALNUM}){re.escape(head)}(?!{_ALNUM})" for head in WORD_HEADS]
        + [rf"(?<!{_ALNUM}){_ALNUM}*{re.escape(head)}(?!{_ALNUM})" for head in SUFFIX_HEADS]
    )
)


def canonical_tag(tag_key: str) -> str:
    """Forma canónica de una etiqueta ya normalizada: guiones y espacios a uno y tabla de alias."""
    collapsed = _SEPARATOR_RUN.sub(" ", tag_key).strip()
    return GENRE_ALIASES.get(collapsed, collapsed)


def canonical_genre(tag_name: str) -> GenreKey | None:
    """Clave de género de una etiqueta de Last.fm, o `None` si se excluye o no tiene cabeza de género."""
    canonical = canonical_tag(normalize_name(tag_name))
    if not canonical or canonical in EXCLUDED_PLACE_TAGS:
        return None
    if any(pattern.search(canonical) for pattern in EXCLUDED_PATTERNS):
        return None
    is_alias_target = canonical in GENRE_ALIASES.values()
    if not is_alias_target and _HEAD_PATTERN.search(canonical) is None:
        return None
    return GenreKey(canonical)


def display_name(genre_key: GenreKey, heaviest_variant: str | None = None) -> str:
    """Nombre para el título «<Nombre> Mix»: grafía fijada, o la variante más pesada con inicial en mayúscula.

    La variante sólo vale si tiene la misma forma canónica que la clave sin pasar por un alias («Post-Hardcore» sí,
    «rock n roll» no: su clave es «rock and roll»).
    """
    fixed = FIXED_DISPLAY_NAMES.get(genre_key)
    if fixed is not None:
        return fixed
    text = genre_key
    if heaviest_variant is not None:
        variant = _SEPARATOR_RUN.sub(" ", normalize_name(heaviest_variant)).strip()
        if variant == genre_key:
            text = heaviest_variant.strip()
    return re.sub(r"(^|[\s\-])(\S)", lambda m: m.group(1) + m.group(2).upper(), text)
