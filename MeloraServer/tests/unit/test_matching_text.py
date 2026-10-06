"""Normalización, etiquetas y equivalencia de nombres (baseline §2).

Primera parte del banco de regresión determinista que pide
`matching-baseline.md` §15.2: sin red, sin corpus, fijando cada regla. Los casos
llevan el identificador del falso negativo o positivo del baseline que
corresponden (FN-n, FP-n) para poder volver a §12 desde aquí.
"""

from __future__ import annotations

import pytest

from melora.catalog.normalization import normalize_v1
from melora.matching.text import (
    SUBSTANTIVE_TAGS,
    TagKind,
    artist_set,
    lax,
    names_equivalent,
    parse_title,
    split_artists,
    strict,
)


# --- Los dos niveles ---------------------------------------------------------


def test_el_nivel_estricto_es_la_normalizacion_congelada_y_no_una_copia() -> None:
    """Dos copias de la misma regla divergen, y ésta la vigila AT-8.

    `variant_key` depende de `normalize_v1` y no puede cambiar nunca
    (ADR-0001 §3). Si el matching tuviera su propia versión «igual pero aparte»,
    el día que una de las dos ganara una regla la otra no se enteraría.
    """
    for value in ["Café", "Don’t", "A — B", "  dos   espacios  ", "Straße"]:
        assert strict(value) == normalize_v1(value)


@pytest.mark.parametrize(
    ("izquierda", "derecha", "caso"),
    [
        ("Don't Stop", "Don’t Stop", "FN-2: apóstrofo recto contra tipográfico"),
        ("Don't Stop", "Dont Stop", "FN-2: con apóstrofo contra sin él"),
        ("Café", "Cafe", "FN-1: con acento contra sin él"),
        # Con el acento **dentro** de la palabra, que es donde de verdad hace
        # falta quitarlo: si en vez de borrarse pasara a espacio, "Mañana"
        # quedaria como "man ana" y dejaria de casar. El caso de arriba no lo
        # cubre -- con el acento al final, el colapso de espacios lo tapa --, y
        # lo descubrio la prueba de mutacion, no la lectura.
        ("Mañana", "Manana", "FN-1: acento interior"),
        ("Cafés", "Cafes", "FN-1: acento interior, otra palabra"),
        ("Hip-Hop", "Hip Hop", "FN-3: guion contra espacio"),
        ("Song – Live", "Song - Live", "FN-3: guion largo contra corto"),
        ("Hello!", "Hello", "puntuación de adorno"),
    ],
)
def test_el_nivel_laxo_cierra_los_falsos_negativos_del_baseline(
    izquierda: str, derecha: str, caso: str
) -> None:
    """§12.2: estos pares son distintos para el baseline y son la misma canción."""
    assert lax(izquierda) == lax(derecha), caso


def test_el_apostrofo_se_borra_y_el_guion_separa() -> None:
    """No es simetría: son dos papeles distintos de la puntuación.

    El apóstrofo está **dentro** de una palabra, así que sustituirlo por espacio
    la parte en dos y deja de casar con la grafía sin apóstrofo. El guion
    **separa** palabras, y borrarlo las pegaría.
    """
    assert lax("Don't") == "dont"
    assert lax("Hip-Hop") == "hip hop"


# --- El parser de etiquetas (§2.6) -------------------------------------------


@pytest.mark.parametrize(
    "titulo",
    ["Song (Live)", "Song [Live]", "Song - Live", "Song (Live at Wembley)"],
)
def test_las_tres_sintaxis_de_etiqueta_se_reconocen_igual(titulo: str) -> None:
    """La fragilidad principal del baseline (§10.2).

    Allí la regla mira «la cola sobrante», así que «Song (Live)» y
    «Song - Live» se tratan distinto: una de las dos formas no deja cola.
    """
    parsed = parse_title(titulo)

    assert parsed.core == "song"
    assert TagKind.LIVE in parsed.substantive


def test_una_palabra_que_contiene_una_etiqueta_no_la_activa() -> None:
    """§2.4: el falso positivo clásico. «Olive» no es «live»."""
    parsed = parse_title("Storm (Olive Edition)")

    assert parsed.core == "storm"
    assert not parsed.substantive


@pytest.mark.parametrize(
    ("titulo", "etiqueta"),
    [
        ("Song (Remastered 2011)", TagKind.REMASTER),
        ("Song (Deluxe Edition)", TagKind.DELUXE),
        ("Song (Radio Edit)", TagKind.RADIO_EDIT),
        ("Song (Extended Mix)", TagKind.EXTENDED),
    ],
)
def test_las_cosmeticas_se_extraen_pero_no_son_sustantivas(
    titulo: str, etiqueta: TagKind
) -> None:
    """ADR-0001 §106: se extraen para poder cambiar de política sin reimplementar,
    y por defecto se toleran como hace el baseline.
    """
    parsed = parse_title(titulo)

    assert etiqueta in parsed.tags, "deberia haberse extraido"
    assert etiqueta not in SUBSTANTIVE_TAGS, "y no deberia contar como otra grabacion"
    assert parsed.core == "song"


def test_una_cola_que_no_dice_nada_es_parte_del_titulo() -> None:
    """«Tom - Jerry» no es una versión de «Tom».

    Tratar toda cola tras un guion como etiqueta destrozaría los títulos que
    llevan guion de verdad, que son muchos.
    """
    assert parse_title("Tom - Jerry").core == "tom jerry"


@pytest.mark.parametrize(
    "titulo",
    [
        "Walk On Water (feat. Beyoncé)",
        "Walk On Water [ft. Beyoncé]",
        "Walk On Water feat. Beyoncé",
    ],
)
def test_el_invitado_sale_del_titulo_y_no_contamina_el_nucleo(titulo: str) -> None:
    parsed = parse_title(titulo)

    assert parsed.core == "walk on water"
    assert parsed.featured == ("beyonce",)


# --- Artistas (§2.5, §2.2) ---------------------------------------------------


def test_los_invitados_se_parten_siempre_y_no_solo_en_la_ruta_de_album() -> None:
    """§2.5, y es un falso negativo real del baseline.

    Allí los invitados se parten al **construir** objetos de pista, nunca al
    filtrar candidatos. Así que si YouTube Music entrega «A & B» como un solo
    artista y el origen dice `["A", "B"]`, el candidato correcto se descarta.
    """
    assert split_artists("A & B feat. C") == ["a", "b", "c"]
    assert artist_set("Daft Punk & Pharrell") & artist_set(["Daft Punk"])


def test_un_nombre_con_coma_sigue_casando_con_su_grafia_sin_coma() -> None:
    """«Tyler, The Creator» contra «Tyler The Creator» (FN del §2.2).

    La coma separa artistas **y** forma parte de algunos nombres. Partir
    siempre arregla «A, B» y rompe a Tyler; conservar las dos granularidades
    arregla los dos.
    """
    assert artist_set("Tyler, The Creator") & artist_set("Tyler The Creator")


def test_dos_artistas_distintos_no_solapan() -> None:
    """La contraprueba. Sin ella, lo de arriba se cumpliría devolviendo todo."""
    assert not (artist_set("Eminem") & artist_set("Beyoncé"))


def test_el_conjunto_acepta_cadena_y_lista_porque_el_proveedor_da_las_dos() -> None:
    """La búsqueda de álbumes da `artist` (cadena); las pistas, `artists[]`."""
    assert artist_set("Daft Punk") == artist_set(["Daft Punk"])


# --- La regla de equivalencia (§2.3) -----------------------------------------


@pytest.mark.parametrize(
    ("origen", "candidato", "casan", "caso"),
    [
        ("Song", "Song", True, "idénticos"),
        ("Song", "Song (Deluxe)", True, "sufijo cosmético: se tolera"),
        ("Song", "Song (Remastered 2023)", True, "sufijo cosmético"),
        ("Song", "Song (Live)", False, "sufijo sustantivo: otra grabación"),
        ("Song", "Song - Live", False, "misma regla, otra sintaxis"),
        ("Song", "Song (Remix)", False, "otra grabación"),
        ("Storm", "A Perfect Storm", False, "no hay contención, solo prefijo"),
        ("U", "Unplugged", False, "prefijo demasiado corto para ser señal"),
        ("", "Song", False, "vacío nunca casa"),
        ("Song (Live)", "Song", False, "simétrica: da igual el lado"),
    ],
)
def test_la_regla_de_equivalencia_conserva_la_semantica_del_baseline(
    origen: str, candidato: str, casan: bool, caso: str
) -> None:
    """Se conserva **tal cual**: es el filtro duro de título (§5.3) y D-60 dice
    no cambiar el comportamiento base sin datos. Lo que Melora añade va al score.
    """
    assert names_equivalent(origen, candidato) is casan, caso


def test_la_regla_si_corrige_los_apostrofes_y_acentos() -> None:
    """La única diferencia con el baseline, y solo puede juntar grafías.

    NFKC y la unificación de comillas hacen que dos escrituras del mismo texto
    coincidan; nunca que coincidan dos textos distintos. Así que esto cierra
    falsos negativos sin abrir ni un falso positivo.
    """
    assert names_equivalent("Don't Stop", "Don’t Stop")
    assert not names_equivalent("Don't Stop", "Don't Go")


# --- El marcador de invitados no puede comerse el título --------------------


@pytest.mark.parametrize(
    "title",
    [
        "With or Without You",
        "With a Little Help from My Friends",
        "Dancing With Myself",
        "Gone With The Wind",
        "Sleeping With Ghosts",
        "Feat of Clay",
        "Feats of Strength",
    ],
)
def test_una_palabra_en_prosa_no_es_un_credito(title: str) -> None:
    """Medido contra canciones reales, y era un fallo serio.

    `_FEATURING` se aplicaba al título entero y su `.+$` se comía todo lo que
    viniera detrás del marcador, en cualquier posición:

        'With or Without You'  -> núcleo VACÍO
        'Dancing With Myself'  -> 'dancing'
        'Feat of Clay'         -> núcleo VACÍO

    Con el núcleo vacío el componente de título puntúa 0 en vez de 30, así que
    `With or Without You` de U2 se quedaba en 75 sobre 100 y caía a banda Media
    **sin una sola degradación**: Melora preguntaba por una canción que había
    identificado perfectamente.

    La aserción es que el núcleo es el título **entero**, no que «no esté
    vacío»: con `Dancing With Myself` el fallo dejaba `dancing`, que no está
    vacío y habría pasado una prueba más flácida.
    """
    parsed = parse_title(title)

    assert parsed.core == lax(title), f"el núcleo perdió parte del título: {parsed.core!r}"
    assert parsed.featured == ()


@pytest.mark.parametrize(
    ("title", "core", "featured"),
    [
        ("Walk On Water (feat. Beyoncé)", "walk on water", ("beyonce",)),
        ("Despacito (with Justin Bieber)", "despacito", ("justin bieber",)),
        ("Song feat. Someone", "song", ("someone",)),
        ("Song ft Someone", "song", ("someone",)),
        ("Song featuring Someone", "song", ("someone",)),
    ],
)
def test_un_credito_de_verdad_sigue_reconociendose(
    title: str, core: str, featured: tuple[str, ...]
) -> None:
    """El control positivo, y sin él el arreglo podría ser «no reconocer nada».

    Son los dos casos que hay que distinguir: dentro de un paréntesis vale
    también `with`, porque `Título (with X)` es la convención real de un
    crédito; en texto corrido no, porque ahí ` with ` es prosa.
    """
    parsed = parse_title(title)

    assert parsed.core == core
    assert parsed.featured == featured


def test_with_sigue_valiendo_dentro_de_un_parentesis_y_no_fuera() -> None:
    """La asimetría, afirmada de frente porque es la decisión del arreglo.

    Perder un crédito escrito sin paréntesis cuesta un dato; comerse el título
    cuesta la canción. Por eso `with` se queda dentro del paréntesis y sale del
    texto corrido.
    """
    dentro = parse_title("Despacito (with Justin Bieber)")
    fuera = parse_title("Despacito with Justin Bieber")

    assert dentro.featured == ("justin bieber",)
    assert fuera.featured == (), "«with» en texto corrido no es un crédito"
    assert fuera.core == lax("Despacito with Justin Bieber")
