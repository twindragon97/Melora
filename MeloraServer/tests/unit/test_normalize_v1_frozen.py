"""`normalize_v1` está congelada, y aquí es donde eso deja de ser una promesa.

Su docstring dice "congelada para siempre ... un punto fijo y no un alias", y
hasta ahora **la batería no sostenía esa afirmación**. AT-8 inspecciona
`variant.py`, no `normalization.py`, así que lo único que fijaba el
comportamiento eran los siete vectores de `variant_key` -- cuyos
`version_label` son `""`, `""`, `"Kygo Remix"`,
`"En Vivo — Ciudad de México"`, `"Straße"`, `""` y `""`. Consecuencias que
encontró la auditoría de seguridad de M6:

- **Ninguna** entrada de `_QUOTE_TRANSLATION` estaba ejercitada. Borrar la
  tabla entera dejaba toda la batería en verde y cambiaba las claves ya
  emitidas de cualquier etiqueta con comillas tipográficas.
- De `_DASH_TRANSLATION` solo estaba cubierto el em dash. Las otras seis,
  libres.
- El colapso de espacios no estaba cubierto por ningún vector.

Afirmar de más sobre una garantía es el defecto que este proyecto lleva
persiguiendo; una función que no puede cambiar nunca y que nada fija es la
versión más cara de ese defecto, porque el daño no se ve hasta que las claves
ya están emitidas.

**Cada par de abajo es contrato.** Cambiar uno cambia `variant_key` para las
etiquetas afectadas, y eso solo se puede hacer con una migración de identidad,
nunca como limpieza.
"""

from __future__ import annotations

import unicodedata

import pytest

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_v1


def test_la_version_es_1() -> None:
    """Si esto cambia, todo lo de abajo deja de ser la v1 y hay que volver a
    fijar los pares para la versión nueva **sin tocar los de esta**.
    """
    assert NORMALIZER_VERSION == 1


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        # --- Comillas: toda variante de "la misma comilla" colapsa (§4 paso 1).
        ("‘live’", "'live'"),
        ("‚live‛", "'live'"),
        ("“live”", '"live"'),
        ("„live", '"live'),
        ("«live»", '"live"'),
        ("`live`", "'live'"),
        ("´live´", "'live'"),
        # --- Guiones y rayas: todos a guion ASCII.
        ("a‐b", "a-b"),
        ("a‑b", "a-b"),
        ("a‒b", "a-b"),
        ("a–b", "a-b"),
        ("a—b", "a-b"),
        ("a―b", "a-b"),
        ("a−b", "a-b"),
        # --- Espacios: colapso y recorte.
        ("  kygo   remix  ", "kygo remix"),
        ("kygo\tremix", "kygo remix"),
        ("kygo\nremix", "kygo remix"),
        ("kygo remix", "kygo remix"),
        # --- NFKC: compatibilidad y composición.
        ("ＬＩＶＥ", "live"),
        ("é", "é"),
        ("ﬁn", "fin"),
        # --- Plegado de caja: `casefold`, no `lower`.
        ("Straße", "strasse"),
        ("LIVE AT WEMBLEY", "live at wembley"),
        # --- Los dos casos que demuestran por qué la traducción corre a los
        # --- dos lados de NFKC (ver el comentario en `normalization.py`).
        # NFKC **consume** U+00B4: sin la pasada previa esto daba
        # "́live ́".
        ("´live´", "'live'"),
        # NFKC **produce** U+2014 desde U+FE31: sin la pasada posterior el em
        # dash se quedaba sin unificar.
        ("a︱b", "a-b"),
        ("a︲b", "a-b"),
        ("a﹘b", "a-b"),
        ("a⁻b", "a-b"),
        ("a₋b", "a-b"),
        ("`live", "'live"),
        ("｀live", "'live"),
        # --- La cadena vacía y el solo-espacio son la misma clave.
        ("", ""),
        ("   ", ""),
    ],
)
def test_pares_congelados(entrada: str, esperado: str) -> None:
    assert normalize_v1(entrada) == esperado


def test_es_idempotente() -> None:
    """Normalizar dos veces da lo mismo que normalizar una.

    La auditoría lo dejó como hipótesis sin comprobar, y merecía comprobarse:
    `casefold()` corre **después** de NFKC, así que la salida no está
    garantizada NFKC-normal (el caso clásico es `U+0130 İ`, que plieega a `i`
    más un punto combinante). Si la función no fuera idempotente, dos filas
    normalizadas en momentos distintos del pipeline podrían no coincidir, y
    dentro de `variant_key` eso son dos identidades de variante.
    """
    casos = [
        "İstanbul",  # İ mayúscula con punto
        "Straße",
        "ẞ",  # ẞ mayúscula
        "ͅ",  # ypogegrammeni combinante
        "ǰ",  # ǰ
        "En Vivo — Ciudad de México",
        "ＬＩＶＥ",
    ]
    for caso in casos:
        una = normalize_v1(caso)
        assert normalize_v1(una) == una, f"no idempotente para {caso!r}: {una!r}"


def test_la_salida_de_los_casos_congelados_es_nfkc_normal() -> None:
    """El corolario del anterior, dicho como propiedad.

    No se afirma para **toda** entrada Unicode -- eso no es cierto en general
    con `casefold` después de NFKC -- sino para los casos que este proyecto
    fija. Distinguir "lo he comprobado aquí" de "vale siempre" es justo lo que
    faltaba en el docstring original.
    """
    for caso in ["Straße", "En Vivo — Ciudad de México", "Kygo Remix"]:
        salida = normalize_v1(caso)
        assert salida == unicodedata.normalize("NFKC", salida)
