"""M25 P9 S2c: solo la consola y la reconciliacion escriben el fichero del diario a mano.

`append_lines_to_journal` y `append_overridden_to_journal` anexan al FICHERO sin pasar por el espejo: el segundo anula
borrados de cuentas. Que solo la orden `restore-historical` lo haga (con bandera, `instance_id` y servicios parados)
es un invariante, asi que lo guarda esta prueba y no la convencion. Se mira por `ast` cualquier referencia (llamada,
import o paso como valor), no solo las llamadas.
"""

from __future__ import annotations

import ast

from tests.architecture._source_tree import ENTRYPOINTS_ROOT, SRC_ROOT, iter_python_files, parse

GUARDED_NAMES = {"append_overridden_to_journal", "append_lines_to_journal"}
ALLOWED_FILES = {
    ENTRYPOINTS_ROOT / "cli.py",
    SRC_ROOT / "platform" / "security_journal" / "reconcile.py",
    # Define `append_lines_to_journal`; no la llama.
    SRC_ROOT / "platform" / "security_journal" / "writer.py",
}


def _references(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            found.update(alias.name for alias in node.names)
    return found & GUARDED_NAMES


def test_solo_la_consola_y_la_reconciliacion_anexan_al_fichero_del_diario() -> None:
    offenders = [
        f"{path.relative_to(SRC_ROOT)}: {sorted(names)}"
        for path in iter_python_files(SRC_ROOT)
        if path not in ALLOWED_FILES and (names := _references(parse(path)))
    ]
    assert not offenders, offenders


def test_los_llamadores_permitidos_siguen_existiendo() -> None:
    for path in ALLOWED_FILES - {SRC_ROOT / "platform" / "security_journal" / "writer.py"}:
        assert _references(parse(path)), f"{path.name} ya no usa los anexos: actualiza ALLOWED_FILES"
