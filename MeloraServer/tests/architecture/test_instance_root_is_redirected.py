"""La bateria nunca ve el volumen real de instancia.

Si alguien quita la fixture autouse de `tests/conftest.py`, `security_journal_directory()` vuelve a
devolver `/data/instance`, que en Linux (contenedor) existe y es escribible: una prueba que olvide
inyectar el directorio escribiria en los datos reales del operador. Esta prueba es la que avisa.
"""

from __future__ import annotations

from pathlib import Path

from melora.platform import config

REAL_INSTANCE_ROOT = Path("/data/instance")


def test_el_directorio_de_instancia_no_es_el_volumen_real() -> None:
    directory = config.security_journal_directory()

    assert directory != REAL_INSTANCE_ROOT
    assert REAL_INSTANCE_ROOT not in directory.parents


def test_la_constante_de_raiz_esta_redirigida() -> None:
    assert config._INSTANCE_ROOT != REAL_INSTANCE_ROOT
    assert config.security_journal_directory() == config._INSTANCE_ROOT
