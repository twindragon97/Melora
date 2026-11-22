"""M25 P4: la 0086 hereda el cuerpo de `melora_claim_jobs` de la 0037, y eso solo es cierto mientras ninguna
migracion intermedia toque la funcion.

La 0086 reinstala el cuerpo de la 0037 (comprobando su sha256) y su `downgrade` lo restaura. Si una migracion
entre la 0038 y la 0086 reemplazara la funcion, el `upgrade` de la 0086 la revertiria en silencio a la forma de la
0037. Esta prueba lo vigila.

Estatica y sobre el texto, como `test_scheduler_claim_function.py`: leer las migraciones como texto evita
importarlas (importar una migracion ejecuta su modulo y exige Alembic), y la pregunta es solo «¿se nombra la
funcion?», que no necesita `ast`. Una mencion en un comentario tambien cuenta: es preferible un falso positivo que
obliga a mirar a un cambio que pasa desapercibido.

El rango se calcula por el prefijo numerico del nombre del fichero, exclusivo en los dos extremos (0039..0085), asi
que no hay lista de nombres que mantener: una 0087 queda fuera sin editar nada (la 0086 no hereda de ella), y una
0070 nueva que nombre la funcion pone esta prueba en rojo. La 0038 queda fuera por indicacion expresa: nombra la
funcion en su docstring pero no la define.
"""

from __future__ import annotations

import re
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_FUNCTION = "melora_claim_jobs"
_FIRST_EXCLUDED = 38
_INHERITING = 86


def _migrations_between(low: int, high: int) -> list[Path]:
    selected = []
    for path in sorted(_VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py")):
        number = int(re.match(r"(\d{4})_", path.name).group(1))
        if low < number < high:
            selected.append(path)
    return selected


def test_ninguna_migracion_entre_la_0038_y_la_0086_menciona_claim_jobs() -> None:
    in_range = _migrations_between(_FIRST_EXCLUDED, _INHERITING)
    assert in_range, "el rango esta vacio: o las migraciones se movieron o el glob ya no encuentra nada"

    offenders = [path.name for path in in_range if _FUNCTION in path.read_text(encoding="utf-8")]

    assert not offenders, (
        f"{offenders} nombra(n) `{_FUNCTION}`. La 0086 hereda el cuerpo de la funcion de la 0037 y su "
        "`upgrade` lo reinstala: si una de estas migraciones la cambia, la 0086 revierte ese cambio en silencio. "
        "Revisa de donde debe heredar la 0086 (su `_EXPECTED_0037_BODY_SHA256` y su `downgrade`) antes de seguir."
    )


def test_el_rango_incluye_el_fichero_de_la_0037_y_la_0086_a_los_extremos() -> None:
    names = {path.name[:4] for path in _VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py")}
    assert {"0037", "0038", "0086"} <= names
    in_range = {path.name[:4] for path in _migrations_between(_FIRST_EXCLUDED, _INHERITING)}
    assert "0038" not in in_range and "0086" not in in_range and "0039" in in_range and "0085" in in_range
