"""`search.query_text`: validación compartida del texto de búsqueda, sin base."""

from __future__ import annotations

import pytest

from melora.catalog.normalization import normalize_v1
from melora.search.query_text import MAX_NORMALIZED_KEY_BYTES, is_acceptable_search_text
from melora.search.recent_store import _validated


@pytest.mark.parametrize("texto", ["a\x00b", "a\x1bb", "a\nb", "a\tb", "a\x7fb", "a\ud800b"])
def test_rechaza_control_y_sustitutos(texto: str) -> None:
    assert not is_acceptable_search_text(texto)


@pytest.mark.parametrize("texto", ["Canción de Ñandú", "日本語の曲", "👨‍👩‍👧", "x" * 200])
def test_acepta_texto_normal_y_cf_legitimo(texto: str) -> None:
    assert is_acceptable_search_text(texto)


def test_rechaza_clave_que_crece_con_nfkc() -> None:
    texto = "ﷺ" * 200
    assert len(normalize_v1(texto).encode()) > MAX_NORMALIZED_KEY_BYTES
    assert not is_acceptable_search_text(texto)


def test_el_almacen_tambien_lo_rechaza_sin_citar_el_texto() -> None:
    for texto in ("a\x00b", "ﷺ" * 200):
        with pytest.raises(ValueError) as error:
            _validated(texto)
        assert texto not in str(error.value)
