"""M24d §2.6: el campo de redireccion de un artista fusionado se llama exactamente `redirected_from`.

Las piezas S10a-2..5 y el cliente heredan el nombre; una variante en el servidor
(`redirectedFrom`, `redirected_from_id`, `redirected-from`, `REDIRECTED_FROM`...)
partiria el contrato en dos. Los candidatos se buscan sin atender a la caja, pero
la clave exacta se compara CON caja (por eso `REDIRECTED_FROM` cuenta como variante);
la unica forma permitida es la clave exacta.

Permiso expreso: el identificador `REDIRECTED_FROM_KEY` (y `redirected_from_key`).
Si las rutas sacan el literal a una constante compartida, que es lo sensato con
cinco rutas, esta prueba no debe ponerse roja sobre codigo correcto: la constante
vale `"redirected_from"` y el contrato ya esta fijado en la prueba de ruta
(`test_artist_live_resolver_and_route_s10a1.py`), que comprueba la clave **en la
respuesta**. Por eso no hay aqui una prueba de que el literal este en un fichero
concreto: fijaria la forma de la implementacion, no el contrato.
"""

from __future__ import annotations

import re
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "src" / "melora"
# `redirect` o `redirected`, un separador opcional y una palabra de origen o destino,
# con cualquier resto de identificador (`redirected_from2`, `redirected_from_id`).
_CANDIDATE = re.compile(r"redirect(?:ed)?[_-]?(?:from|source|to|by)\w*", re.IGNORECASE)
_EXACT = "redirected_from"
_ALLOWED_CONSTANT = "redirected_from_key"


def is_offender(candidate: str) -> bool:
    """`True` si el texto es una variante del nombre que no es la clave exacta ni su constante."""
    if candidate == _EXACT:
        return False
    return candidate.lower() != _ALLOWED_CONSTANT


def find_offenders(line: str) -> list[str]:
    return [m.group(0) for m in _CANDIDATE.finditer(line) if is_offender(m.group(0))]


def test_la_clave_exacta_existe_en_algun_sitio_de_src() -> None:
    """Red minima sin base de datos: la prueba de ruta que fija el contrato es de integracion y se omite
    en una maquina sin PostgreSQL. No exige fichero ni expresion: solo que la clave exista como literal."""
    literal = f'"{_EXACT}"'
    assert any(literal in path.read_text(encoding="utf-8") for path in _SRC.rglob("*.py"))


def test_ninguna_variante_del_nombre_de_redireccion() -> None:
    offenders: list[str] = []
    for path in _SRC.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for found in find_offenders(line):
                offenders.append(f"{path.relative_to(_SRC)}:{number}: {found}")
    assert not offenders, offenders
