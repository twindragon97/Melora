"""`catalog/variant.py`: vectores fijos de `variant_key` (ADR-0001 §3).

`variant_key` es la clave de convergencia de las descargas y parte pública
del contrato (ADR-0011 §8): **no puede cambiar nunca** para la misma
variante. Estos vectores están calculados a mano, fuera del módulo bajo
prueba (`hashlib.sha1` directo sobre el payload literal de la fórmula de
ADR-0001 §3), para que la prueba detecte una regresión del algoritmo y no
solo una regresión frente a sí misma.
"""

from __future__ import annotations

from melora.catalog.variant import VariantDescriptor, variant_key


def test_variante_original_explicit_sin_etiqueta_ni_remaster() -> None:
    descriptor = VariantDescriptor(
        version_type="original",
        explicitness="explicit",
        version_label="",
        remaster_year=None,
        is_official_audio=True,
    )

    assert variant_key(descriptor) == "7c6fd69aef4fffa20ce9d1a39de239f50fd15c4a"


def test_explicit_y_clean_son_variantes_distintas() -> None:
    """La regla dura de ADR-0001 §3: `explicit` y `clean` nunca convergen."""
    explicit = VariantDescriptor(
        version_type="original",
        explicitness="explicit",
        version_label="",
        remaster_year=None,
        is_official_audio=True,
    )
    clean = VariantDescriptor(
        version_type="original",
        explicitness="clean",
        version_label="",
        remaster_year=None,
        is_official_audio=True,
    )

    assert variant_key(clean) == "d79fd1aca7492dd7071723bc65283d431170172c"
    assert variant_key(explicit) != variant_key(clean)


def test_remix_con_etiqueta_ascii_y_remaster_year() -> None:
    descriptor = VariantDescriptor(
        version_type="remix",
        explicitness="explicit",
        version_label="Kygo Remix",
        remaster_year=2019,
        is_official_audio=False,
    )

    assert variant_key(descriptor) == "13c7adafc8db618386bc2802ecfeedb6412ac4f1"


def test_etiqueta_no_ascii_con_acentos_y_raya_tipografica() -> None:
    """`version_label` pasa por `normalize_v1` -- la versión **congelada**, no
    `normalize_title` --: NFKC, plegado de caja y el em dash unificado a guion
    ASCII antes del hash.

    El nombre importa aquí más que en ningún otro sitio: que **no** pase por
    `normalize_title` es justo lo que AT-8 protege
    (`tests/architecture/test_variant_key_normalizer_pin.py`), porque esa
    función cambia en M11. Este docstring decía lo contrario, dentro del
    fichero al que el siguiente lector vendrá a buscar la regla.
    """
    descriptor = VariantDescriptor(
        version_type="live",
        explicitness="unknown",
        version_label="En Vivo — Ciudad de México",
        remaster_year=None,
        is_official_audio=True,
    )

    assert variant_key(descriptor) == "f555e9b66ff80df236bd43bbd189e9ec1c52f9ee"


def test_is_official_audio_no_participa_en_la_clave() -> None:
    """ADR-0001 §3: "preferencia, no identidad". Cambiarlo no puede mover
    `variant_key`, o un rebind de asset cambiaría la clave de convergencia.
    """
    con_audio_no_oficial = VariantDescriptor(
        version_type="remix",
        explicitness="explicit",
        version_label="Kygo Remix",
        remaster_year=2019,
        is_official_audio=False,
    )
    con_audio_oficial = VariantDescriptor(
        version_type="remix",
        explicitness="explicit",
        version_label="Kygo Remix",
        remaster_year=2019,
        is_official_audio=True,
    )

    assert variant_key(con_audio_no_oficial) == variant_key(con_audio_oficial)


def test_remaster_year_ausente_frente_a_presente_no_colisiona() -> None:
    sin_remaster = VariantDescriptor(
        version_type="remaster",
        explicitness="unknown",
        version_label="",
        remaster_year=None,
        is_official_audio=True,
    )
    con_remaster = VariantDescriptor(
        version_type="remaster",
        explicitness="unknown",
        version_label="",
        remaster_year=1985,
        is_official_audio=True,
    )

    assert variant_key(sin_remaster) != variant_key(con_remaster)


def test_casefold_y_no_lower_esta_congelado_en_la_clave() -> None:
    """La eñe alemana distingue `casefold` de `lower`, y la decisión está
    dentro de un valor que no puede cambiar nunca (ADR-0001 §3).

    `lower("Straße")` deja `"straße"`; `casefold` da `"strasse"`. Con
    `casefold`, las dos grafías del mismo título convergen en la misma
    variante; con `lower` serían dos identidades distintas. Se fija aquí para
    que un cambio a `lower` no pase como una limpieza inocente.
    """
    con_eszett = VariantDescriptor(
        version_type="live",
        explicitness="unknown",
        version_label="Straße",
        remaster_year=None,
        is_official_audio=True,
    )
    con_ss = VariantDescriptor(
        version_type="live",
        explicitness="unknown",
        version_label="Strasse",
        remaster_year=None,
        is_official_audio=True,
    )

    assert variant_key(con_eszett) == variant_key(con_ss)
