"""Validación del almacén de búsquedas recientes, sin base de datos."""

from __future__ import annotations

import pytest

from melora.search.recent_store import MAX_QUERY_LENGTH, _validated


def test_recorta_y_normaliza() -> None:
    texto, clave = _validated("  Metallica ")
    assert texto == "Metallica"
    assert clave == _validated("metallica")[1]


@pytest.mark.parametrize("consulta", ["", "   ", "x" * (MAX_QUERY_LENGTH + 1)])
def test_fuera_de_rango_se_rechaza_sin_citar_el_texto(consulta: str) -> None:
    with pytest.raises(ValueError) as error:
        _validated(consulta)
    assert "xxx" not in str(error.value)


def test_el_limite_de_200_se_admite() -> None:
    assert _validated("x" * MAX_QUERY_LENGTH)[0] == "x" * MAX_QUERY_LENGTH
