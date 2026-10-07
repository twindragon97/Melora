"""Normalización, etiquetas de versión y equivalencia de nombres (baseline §2).

El baseline normaliza con **tres** operaciones y compara con una regla de
prefijo. Esa pobreza es la causa documentada de sus falsos negativos FN-1…FN-6
(`matching-baseline.md` §12.2): «Don't» no casa con «Don’t», «Café» no casa con
«Cafe». §2.6 pide dos niveles y un parser de etiquetas, y eso es lo que hay aquí.

**Dos niveles, y por qué no uno.**

- *Estricto*: para decidir si dos cosas son **la misma grabación**. Conserva la
  puntuación estructural -- paréntesis, corchetes, guiones -- porque el parser de
  etiquetas la necesita para saber dónde empieza «(Live)».
- *Laxo*: para comparar el **núcleo** del título. Sin acentos, sin puntuación,
  sin las etiquetas ya extraídas.

Usar solo el laxo perdería las etiquetas, que son justo lo que distingue una
grabación de otra. Usar solo el estricto devolvería al falso negativo del
baseline.

**Qué NO se toca.** `catalog.normalization.normalize_v1` está congelada: es la
base de `variant_key`, que no puede cambiar nunca (ADR-0001 §3, AT-8). Aquí se
**reutiliza** como nivel estricto, no se reimplementa -- dos copias de la misma
regla divergen -- y no se toca.

Tampoco se tocan `normalize_title` / `normalize_name`, que escriben las columnas
`*_normalized` del catálogo. Su docstring preveía que M11 las subiría a una
`normalize_v2`; no hace falta: el matching compara **candidatos de un proveedor**
contra un objetivo, no filas del catálogo contra sí mismas. Cambiarlas obligaría
a renormalizar lo ya guardado sin que M11 gane nada. Queda disponible para M7, si
su búsqueda lo necesita.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from melora.catalog.normalization import normalize_v1


class TagKind(StrEnum):
    """Las etiquetas de versión que el parser reconoce.

    La división en sustantivas y cosméticas es la decisión de producto que lleva
    dentro este módulo, y viene del baseline §2.4 y §10:

    - **Sustantiva**: marca *otra grabación*. Un desacuerdo cuesta −40 en el
      score (§6.3) y en la práctica descarta.
    - **Cosmética**: la misma grabación con otro envoltorio. Se tolera.

    El baseline trata `remaster`, `radio edit`, `extended`, `deluxe` y
    `mono`/`stereo` como cosméticas, y ADR-0001 §104-106 dice que Melora las
    extrae igualmente **pero las trata igual que el baseline por defecto**, para
    poder cambiar de política sin reimplementar. Eso es exactamente lo que
    permite tenerlas aquí nombradas y en `COSMETIC_TAGS`.
    """

    LIVE = "live"
    REMIX = "remix"
    ACOUSTIC = "acoustic"
    INSTRUMENTAL = "instrumental"
    DEMO = "demo"
    COVER = "cover"
    KARAOKE = "karaoke"
    UNPLUGGED = "unplugged"
    TRIBUTE = "tribute"

    REMASTER = "remaster"
    RADIO_EDIT = "radio_edit"
    EXTENDED = "extended"
    DELUXE = "deluxe"
    MONO = "mono"
    STEREO = "stereo"
    VERSION = "version"
    BONUS = "bonus"
    SPED_UP = "sped_up"
    SLOWED = "slowed"


#: Un desacuerdo aquí significa que son grabaciones distintas (§6.3, −40).
SUBSTANTIVE_TAGS = frozenset(
    {
        TagKind.LIVE,
        TagKind.REMIX,
        TagKind.ACOUSTIC,
        TagKind.INSTRUMENTAL,
        TagKind.DEMO,
        TagKind.COVER,
        TagKind.KARAOKE,
        TagKind.UNPLUGGED,
        TagKind.TRIBUTE,
    }
)

#: La misma grabación con otro envoltorio. Se extraen para poder cambiar de
#: política algún día, pero por defecto se toleran como hace el baseline.
COSMETIC_TAGS = frozenset(TagKind) - SUBSTANTIVE_TAGS

#: Texto (ya normalizado en estricto) que denota cada etiqueta. El orden importa
#: dentro de cada lista: se prueba el más específico primero, para que
#: «radio edit» no lo capture «edit» ni «extended mix» lo capture «mix».
_TAG_PATTERNS: tuple[tuple[TagKind, tuple[str, ...]], ...] = (
    (TagKind.RADIO_EDIT, ("radio edit", "radio version")),
    (TagKind.EXTENDED, ("extended mix", "extended version", "extended", "club mix")),
    (TagKind.REMASTER, ("remastered", "remaster")),
    (TagKind.UNPLUGGED, ("unplugged",)),
    (TagKind.INSTRUMENTAL, ("instrumental",)),
    (TagKind.KARAOKE, ("karaoke",)),
    (TagKind.ACOUSTIC, ("acoustic", "acustico")),
    (TagKind.TRIBUTE, ("tribute",)),
    (TagKind.COVER, ("cover",)),
    (TagKind.DEMO, ("demo",)),
    (TagKind.LIVE, ("live", "en vivo", "en directo", "directo")),
    (TagKind.REMIX, ("remix", "rmx")),
    (TagKind.SPED_UP, ("sped up", "speed up", "spedup")),
    (TagKind.SLOWED, ("slowed", "slowed reverb", "slowed + reverb")),
    (TagKind.DELUXE, ("deluxe",)),
    (TagKind.BONUS, ("bonus track", "bonus")),
    (TagKind.MONO, ("mono",)),
    (TagKind.STEREO, ("stereo",)),
    (TagKind.VERSION, ("version",)),
)

#: `(...)`, `[...]` y ` - cola`: las tres sintaxis de §2.6.
_BRACKETED = re.compile(r"[\(\[]([^)\]]*)[\)\]]")
_TRAILING_DASH = re.compile(r"\s[-–—]\s(.+)$")

#: `feat. X`, `ft X`, `featuring X`, `with X`. Se exige frontera de palabra para
#: que «Daft Punk» no active «ft».
#:
#: Decía «`con X`» y no es lo que implementa (CR-14). El español no está
#: soportado aquí, y escribirlo en el comentario hacía creer que sí -- que es
#: peor que no tenerlo, porque nadie va a buscar lo que cree que ya existe.
_FEATURING = re.compile(
    r"\b(?:feat|feats|ft|featuring|with)\b\.?\s*(.+)$",
    re.IGNORECASE,
)

#: El mismo marcador, pero para el **texto corrido** del título, donde no hay
#: un paréntesis que diga «esto es un crédito y no la canción».
#:
#: Medido, y el fallo era grave: `_FEATURING` se aplicaba al título entero y su
#: `.+$` se comía todo lo que viniera detrás del marcador, en cualquier
#: posición:
#:
#:     'With or Without You'                 -> núcleo VACÍO
#:     'Dancing With Myself'                 -> 'dancing'
#:     'Gone With The Wind'                  -> 'gone'
#:     'With a Little Help from My Friends'  -> núcleo VACÍO
#:     'Feat of Clay'                        -> núcleo VACÍO
#:
#: Con el núcleo vacío el componente de título puntúa 0 en vez de 30, así que
#: `With or Without You` de U2 se quedaba en 75 sobre 100 y caía a banda Media
#: **sin una sola degradación**, solo por no llegar al corte. Melora preguntaba
#: por una canción que había identificado perfectamente.
#:
#: Dos cambios, y los dos son asimétricos a propósito:
#:
#: - **`with` no entra aquí.** `Título (with X)` es la convención real de un
#:   crédito, y eso lo sigue recogiendo `_FEATURING` dentro del paréntesis. Un
#:   ` with ` en texto corrido es prosa casi siempre. Perder un crédito escrito
#:   sin paréntesis cuesta un dato; comerse el título cuesta la canción.
#: - **`feat` y `feats` exigen el punto.** Como crédito se escribe `feat.`
#:   prácticamente siempre; como palabra inglesa normal -- «Feat of Clay»,
#:   «feats of strength» -- no lleva punto. `ft` y `featuring` no lo exigen
#:   porque no son palabras que aparezcan en un título por su cuenta.
_FEATURING_IN_RUNNING_TEXT = re.compile(
    r"\b(?:(?:feat|feats)\.|(?:ft|featuring)\b\.?)\s*(.+)$",
    re.IGNORECASE,
)

#: Separadores de una lista de artistas dentro de un mismo texto.
_ARTIST_SPLIT = re.compile(r"\s*(?:,|&|\+|/|\bx\b|\band\b|\by\b)\s*", re.IGNORECASE)

#: Se **borran**, no se sustituyen por espacio. `strict` ya ha unificado todas
#: las variantes tipográficas a estas dos, así que basta con las canónicas.
#: Importa: con sustitución por espacio, «Don't Stop» quedaba como `don t stop`
#: y no casaba con «Dont Stop», que es una grafía frecuentísima en YouTube
#: Music. El resto de la puntuación sí pasa a espacio, porque un guion o una
#: barra **separan** palabras («Hip-Hop» -> `hip hop`).
_ELIDED = re.compile(r"['\"]")
_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")

#: §2.3: por debajo de esto, un prefijo no es señal. Evita que «U» case con
#: «Unplugged». Público porque `scoring.py` aplica la misma regla y tenía su
#: propia copia (CR-18).
MIN_PREFIX_LENGTH = 4
_MIN_PREFIX_LENGTH = MIN_PREFIX_LENGTH


def strict(value: str) -> str:
    """Nivel estricto: `normalize_v1`, reutilizada tal cual.

    No se reimplementa a propósito: dos copias de la misma regla divergen, y
    ésta está congelada y vigilada por AT-8.
    """
    return normalize_v1(value)


def lax(value: str) -> str:
    """Nivel laxo: el estricto, sin acentos y sin puntuación.

    Para comparar núcleos de título. Aquí sí se quitan los acentos -- la causa
    de FN-1 del baseline -- porque a este nivel «Café» y «Cafe» **son** la misma
    palabra; a nivel estricto no se quitan, porque allí se está decidiendo
    identidad y no parecido.
    """
    folded = unicodedata.normalize("NFKD", strict(value))
    without_accents = "".join(ch for ch in folded if not unicodedata.combining(ch))
    without_quotes = _ELIDED.sub("", without_accents)
    without_punctuation = _PUNCTUATION.sub(" ", without_quotes)
    return _WHITESPACE.sub(" ", without_punctuation).strip()


@dataclass(frozen=True, slots=True)
class ParsedTitle:
    """Un título partido en lo que de verdad lo identifica.

    `core` está en nivel laxo y ya sin etiquetas ni invitados: es lo que se
    compara. `tags` lleva **todas** las reconocidas, cosméticas incluidas, para
    que cambiar la política no exija reimplementar el parser.
    """

    core: str
    tags: frozenset[TagKind]
    featured: tuple[str, ...]

    @property
    def substantive(self) -> frozenset[TagKind]:
        """Las que significan *otra grabación*."""
        return self.tags & SUBSTANTIVE_TAGS

    @property
    def cosmetic(self) -> frozenset[TagKind]:
        return self.tags & COSMETIC_TAGS


def parse_title(title: str) -> ParsedTitle:
    """Parte un título en núcleo, etiquetas e invitados (§2.6).

    Esto es lo que resuelve de un golpe la fragilidad principal del baseline
    (§10): allí «Song (Live)» y «Song - Live» se tratan distinto, porque la
    regla mira «la cola sobrante» y una de las dos formas no deja cola. Aquí las
    tres sintaxis se reconocen igual.
    """
    normalized = strict(title)

    blocks: list[str] = []

    def _capture(match: re.Match[str]) -> str:
        blocks.append(match.group(1))
        return " "

    without_brackets = _BRACKETED.sub(_capture, normalized)

    # La cola tras « - » solo cuenta como bloque si de verdad dice algo: si no
    # contiene ninguna etiqueta ni un `feat.`, es parte del título («Tom - Jerry»
    # no es una versión de «Tom»).
    trailing = _TRAILING_DASH.search(without_brackets)
    if trailing is not None and _says_something(trailing.group(1)):
        blocks.append(trailing.group(1))
        without_brackets = without_brackets[: trailing.start()]

    tags: set[TagKind] = set()
    featured: list[str] = []
    for block in blocks:
        tags.update(_tags_in(block))
        featured.extend(_featured_in(block))

    # Un `feat.` puede ir suelto, sin paréntesis, al final del título -- pero
    # con el patrón del texto corrido, que no se lleva por delante media
    # canción cuando el título dice « with » o «Feat» en prosa.
    featured.extend(_featured_in(without_brackets, _FEATURING_IN_RUNNING_TEXT))
    without_brackets = _FEATURING_IN_RUNNING_TEXT.sub(" ", without_brackets)

    return ParsedTitle(
        core=lax(without_brackets),
        tags=frozenset(tags),
        featured=tuple(dict.fromkeys(featured)),
    )


def _says_something(block: str) -> bool:
    return bool(_tags_in(block)) or _FEATURING.search(block) is not None


def _tags_in(block: str) -> set[TagKind]:
    """Las etiquetas de un bloque, con frontera de palabra.

    La frontera es lo que impide el falso positivo clásico del baseline:
    «Storm (Olive Edition)» **sí** es «Storm», porque «Olive» no es la palabra
    «live» (§2.4).
    """
    text = lax(block)
    found: set[TagKind] = set()
    for kind, patterns in _TAG_PATTERNS:
        for pattern in patterns:
            if re.search(rf"\b{re.escape(pattern)}\b", text):
                found.add(kind)
                break
    return found


def _featured_in(block: str, pattern: re.Pattern[str] = _FEATURING) -> list[str]:
    """Los artistas acreditados tras el marcador, con el patrón que toque.

    El patrón es un parámetro porque dentro de un paréntesis y en el texto
    corrido del título no se puede reconocer lo mismo: `(with X)` es un crédito
    y `With or Without You` no.
    """
    match = pattern.search(block)
    if match is None:
        return []
    return split_artists(match.group(1))


def split_artists(value: str) -> list[str]:
    """Parte «A & B feat. C» en nombres sueltos, normalizados en laxo.

    **Siempre**, no solo en la ruta de álbum. El baseline parte los invitados
    únicamente al construir objetos de pista, nunca al filtrar candidatos
    (§2.5), y por eso descarta el candidato correcto cuando YouTube Music
    entrega «A & B» como un solo artista y el origen dice `["A", "B"]`. Es uno
    de sus falsos negativos, y se corrige aquí haciéndolo en el único sitio por
    el que pasan todas las comparaciones.
    """
    without_featuring = _FEATURING.sub(lambda m: f", {m.group(1)}", value)
    parts = (lax(part) for part in _ARTIST_SPLIT.split(without_featuring))
    return [part for part in parts if part]


def artist_set(names: object) -> frozenset[str]:
    """El conjunto de artistas normalizados de un objetivo o un candidato.

    Acepta una cadena o un iterable de cadenas. Las dos formas se usan: un
    objetivo trae `artists[]` y un álbum o un candidato también, pero un nombre
    suelto -- «A, B» en un solo campo de texto -- se puede pasar tal cual y se
    parte por `_granularities`.
    """
    if names is None:
        return frozenset()
    values = (names,) if isinstance(names, str) else names
    collected: set[str] = set()
    for name in values:  # type: ignore[union-attr]
        if isinstance(name, str):
            collected.update(_granularities(name))
    return frozenset(collected)


def _granularities(name: str) -> set[str]:
    """Las partes de un nombre **y** el nombre entero, cuando se partió.

    La coma es el separador habitual de varios artistas y, a la vez, parte de
    algunos nombres: «Tyler, The Creator». Partir siempre arregla «A, B» y
    rompe a Tyler -- quedaría `{tyler, the creator}`, que no solapa con el
    `{tyler the creator}` de un candidato que lo escriba sin coma. Es un falso
    negativo real del baseline (§2.2) que partir, por sí solo, no arregla.

    Conservar las dos granularidades lo resuelve sin aflojar nada: el filtro de
    artista exige **al menos un nombre idéntico**, así que añadir el nombre
    completo solo puede crear coincidencias entre textos que de verdad son el
    mismo. Nunca puede hacer que casen dos artistas distintos.
    """
    parts = split_artists(name)
    if len(parts) <= 1:
        return set(parts)
    whole = lax(name)
    return {*parts, whole} if whole else set(parts)


def names_equivalent(left: str, right: str) -> bool:
    """La regla de equivalencia del baseline (§2.3), con su semántica exacta.

    Se conserva **tal cual** porque es el filtro duro de título (§5.3) y D-60
    dice no cambiar el comportamiento base sin datos. Lo que Melora añade va en
    el score, no aquí: endurecer este filtro sí cambiaría qué se descarta.

    La única diferencia es que opera sobre el nivel estricto en vez de sobre
    casefold+espacios, lo que corrige los falsos negativos de apóstrofe y guion
    sin aflojar nada: NFKC y la unificación de comillas solo pueden hacer que
    dos grafías del mismo texto coincidan, nunca que coincidan dos textos
    distintos.
    """
    a, b = strict(left), strict(right)
    if not a or not b:
        return False
    if a == b:
        return True

    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) < _MIN_PREFIX_LENGTH:
        return False
    if not longer.startswith(shorter):
        return False
    return not _tags_in(longer[len(shorter) :]) & SUBSTANTIVE_TAGS
