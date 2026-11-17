"""M24d §2.6: el campo de redireccion de un artista fusionado se llama exactamente `redirected_from`.

Las piezas S10a-2..5 y el cliente heredan el nombre; una variante en el servidor
(`redirectedFrom`, `redirected_from_id`...) partiria el contrato en dos.
"""

from __future__ import annotations

import re
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "src" / "melora"
_VARIANT = re.compile(r"redirected[_-]?from[_a-z]+|redirectedfrom|redirect[_-]?ed[_-]?(?:to|by)\b", re.I)
_EXACT = "redirected_from"


def _python_files() -> list[Path]:
    return [path for path in _SRC.rglob("*.py")]


def test_ninguna_variante_del_nombre_de_redireccion() -> None:
    offenders: list[str] = []
    for path in _python_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in _VARIANT.finditer(line):
                if match.group(0) != _EXACT:
                    offenders.append(f"{path.relative_to(_SRC)}:{number}: {match.group(0)}")
    assert not offenders, offenders


def test_el_nombre_exacto_esta_en_la_ruta_de_artista() -> None:
    route = (_SRC / "interfaces" / "http" / "routes" / "catalog.py").read_text(encoding="utf-8")
    assert f'body["{_EXACT}"]' in route
