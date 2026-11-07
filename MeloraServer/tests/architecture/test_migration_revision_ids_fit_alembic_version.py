"""Los ids de revision caben en `alembic_version.version_num`, que Alembic crea como VARCHAR(32).

La 0061 llego a tener 39 caracteres y `apply_migrations()` fallaba con StringDataRightTruncationError.
"""

from __future__ import annotations

import ast
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_VERSION_NUM_LENGTH = 32


def _declared_ids() -> list[tuple[str, str, str]]:
    """(fichero, nombre, valor) de cada `revision` y `down_revision` con valor de texto."""
    found: list[tuple[str, str, str]] = []
    for path in sorted(_VERSIONS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                name, value = node.target.id, node.value
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name, value = node.targets[0].id, node.value
            else:
                continue
            if name in ("revision", "down_revision") and isinstance(value, ast.Constant) and isinstance(value.value, str):
                found.append((path.name, name, value.value))
    return found


def test_hay_ids_que_comprobar() -> None:
    names = {name for _, name, _ in _declared_ids()}
    assert names == {"revision", "down_revision"}


def test_todo_id_de_revision_cabe_en_version_num() -> None:
    too_long = [(f, n, v, len(v)) for f, n, v in _declared_ids() if len(v) > _VERSION_NUM_LENGTH]
    assert too_long == []
