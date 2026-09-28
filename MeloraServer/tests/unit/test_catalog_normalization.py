"""`catalog/normalization.py`: paso 1 + paso 5 de ADR-0001 §4 (M6 §2.2).

Solo se prueba lo que M6 implementa: NFKC, minúsculas, colapso de espacios,
comillas y guiones unificados. Nada de extracción de variante, `feat.`,
léxico negativo ni `title_tokens` -- eso es M11 y no existe todavía.
"""

from __future__ import annotations

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title


def test_normalizer_version_es_1() -> None:
    assert NORMALIZER_VERSION == 1


def test_minusculas_y_colapso_de_espacios_simples() -> None:
    assert normalize_title("  Bohemian   Rhapsody  ") == "bohemian rhapsody"


def test_tabuladores_y_saltos_de_linea_colapsan_como_un_solo_espacio() -> None:
    assert normalize_title("Bohemian\tRhapsody\n\nQueen") == "bohemian rhapsody queen"


def test_acentos_por_combinacion_se_componen_por_nfkc() -> None:
    """`"e" + U+0301 (acento agudo combinante)` tiene que normalizar igual
    que el carácter ya compuesto `"é"`.
    """
    descompuesto = "café"  # café con acento combinante suelto
    compuesto = "café"

    assert normalize_title(descompuesto) == normalize_title(compuesto) == "café"


def test_caracteres_de_ancho_completo_se_pliegan_por_nfkc() -> None:
    """Dígitos/letras de ancho completo (habituales en metadatos de origen
    asiático) son equivalencias de compatibilidad que NFKC resuelve.
    """
    ancho_completo = "ＡＢＣ"  # ＡＢＣ
    assert normalize_title(ancho_completo) == "abc"


def test_comillas_tipograficas_se_unifican() -> None:
    assert normalize_title("‘Hey’ “Jude”") == "'hey' \"jude\""


def test_guion_en_dash_y_em_dash_se_unifican_a_guion_ascii() -> None:
    assert normalize_title("Live – Wembley") == "live - wembley"
    assert normalize_title("Live — Wembley") == "live - wembley"


def test_espacios_multiples_y_mixtos_colapsan_a_uno_solo() -> None:
    assert normalize_title("Kygo   Remix   feat.   Artist") == (
        "kygo remix feat. artist"
    )


def test_normalize_name_aplica_la_misma_regla_que_normalize_title() -> None:
    assert normalize_name("  Kendrick   Lamar  ") == normalize_title("  Kendrick   Lamar  ")
