"""M24a-1a S3: `_JOURNAL_KINDS` de la 0056 es una tupla literal y coincide con el formato."""

from __future__ import annotations

import ast
from pathlib import Path

from melora.platform.security_journal.format import JOURNAL_KINDS

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0056_security_journal.py"
)


def _literal_kinds() -> tuple[str, ...]:
    for node in ast.parse(_MIGRATION.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "_JOURNAL_KINDS" for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("_JOURNAL_KINDS no esta como tupla literal en la 0056")


def test_journal_kinds_tiene_los_nueve_valores() -> None:
    kinds = _literal_kinds()
    assert len(kinds) == 9
    assert "tombstones_overridden" in kinds
    assert "external_account_unlinked" not in kinds


def test_el_formato_y_la_migracion_comparten_los_tipos() -> None:
    assert _literal_kinds() == JOURNAL_KINDS


def test_la_0056_cuelga_de_la_0055() -> None:
    tree = ast.parse(_MIGRATION.read_text(encoding="utf-8"))
    values = {
        node.target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value
    }
    assert values["down_revision"] == "0055_user_subject_digest"
