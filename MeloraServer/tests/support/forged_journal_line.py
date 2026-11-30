"""Una linea de diario AUTOCOHERENTE con la generacion que se le pida, incluida una que el escritor prohibe.

Existe porque `build_line` **rechaza** `generation < 1` (`format.py`), que es precisamente la asimetria que estas
pruebas cubren: el escritor lo prohibe y el lector, hasta el 2026-11-30, lo aceptaba. Con `build_line` la linea ni
podria construirse y las pruebas quedarian sin cobertura, asi que se siembra a mano.

**Vive aqui, en un solo sitio, a proposito.** Lo usan **tres** pruebas: la del lector (`parse_line`, en
`tests/unit/test_security_journal_format.py`), la del escritor (que el camino de la cola salga como `JournalCorrupt`,
en `tests/unit/test_security_journal_writer.py`) y la del importador (la ventana de recursion, en
`tests/unit/test_security_journal_import.py`, que necesita anidar el payload mas alla de lo que `build_line`
tolera). Si el forjado deja de ser fiel —otro orden de campos, otra forma de
calcular el sha— las dos pruebas se volverian **vacuas a la vez** y ninguna avisaria: se negarian por la forma canonica
o por el sha en vez de por la generacion, que es lo que dicen medir. Un `match` en cada una lo detecta, y tener el
forjado en un solo cuerpo hace que arreglarlo sea un sitio y no dos.

El sha se calcula con el **mismo** helper que usa `build_line`, asi que la linea es indistinguible de una legitima
salvo en el campo que se quiere forzar.
"""

from __future__ import annotations

import uuid
from typing import Any

from melora.platform.security_journal.format import GENESIS_PREV, _line_hash, canonical_json

_AT = "2026-11-06T10:00:00.000000Z"


def forged_line(
    generation: object,
    *,
    instance_id: uuid.UUID,
    subject_digest: bytes,
    kind: str = "user_disabled",
    prev: str = GENESIS_PREV,
    overrides: dict[str, object] | None = None,
) -> str:
    """Linea canonica y con su `sha256` correcto, con `generation` tal cual se pase (tipo incluido).

    `overrides` fuerza cualquier otro campo (`v`, `at`, `payload`...) con el tipo que se pida, ANTES de calcular el
    sha: es lo que hace la linea autocoherente aunque el campo no sea de un tipo que `build_line` pueda emitir.
    """
    reserved = {"sha256", "generation"} & set(overrides or {})
    if reserved:
        # `sha256` en el cuerpo haria que el hash se calcule sobre un cuerpo que ya lo lleva (prueba vacua en
        # silencio); `generation` pisaria el argumento posicional sin avisar.
        raise ValueError(f"overrides no admite {sorted(reserved)}: usa el argumento propio o deja que se calcule")
    body: dict[str, Any] = {
        "v": 1,
        "kind": kind,
        "instance_id": str(instance_id),
        "generation": generation,
        "at": _AT,
        "subject_digest": subject_digest.hex(),
        "digest_key_version": 1,
        "payload": {},
        "prev": prev,
        **(overrides or {}),
    }
    return canonical_json({**body, "sha256": _line_hash(body)})
