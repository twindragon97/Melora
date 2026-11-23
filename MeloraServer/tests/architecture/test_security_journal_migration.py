"""M24a-1a S3 / M25 P6: los tipos del diario son tuplas literales y coinciden con el formato.

La 0056 creo el CHECK con nueve valores; la 0087 lo amplia al decimo (`external_account_unlinked`). El formato
coincide con la ultima.
"""

from __future__ import annotations

import ast
from pathlib import Path

from melora.platform.security_journal.format import JOURNAL_KINDS

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0056_security_journal.py"
_EXTENDING_MIGRATION = _VERSIONS / "0087_credential_state_and_kind.py"


def _literal_tuple(path: Path, name: str) -> tuple[str, ...]:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} no esta como tupla literal en {path.name}")


def _literal_kinds() -> tuple[str, ...]:
    return _literal_tuple(_MIGRATION, "_JOURNAL_KINDS")


def test_journal_kinds_de_la_0056_tiene_los_nueve_valores() -> None:
    kinds = _literal_kinds()
    assert len(kinds) == 9
    assert "tombstones_overridden" in kinds
    assert "external_account_unlinked" not in kinds


def test_la_0087_amplia_el_check_al_decimo_valor() -> None:
    kinds = _literal_tuple(_EXTENDING_MIGRATION, "_JOURNAL_KINDS")
    assert len(kinds) == 10
    assert kinds[:9] == _literal_kinds()
    assert kinds[9] == "external_account_unlinked"


def test_el_formato_y_la_ultima_migracion_comparten_los_tipos() -> None:
    assert _literal_tuple(_EXTENDING_MIGRATION, "_JOURNAL_KINDS") == JOURNAL_KINDS


def test_credential_state_es_una_tupla_literal() -> None:
    assert _literal_tuple(_EXTENDING_MIGRATION, "_CREDENTIAL_STATES") == ("ok", "must_change")


def test_la_0056_cuelga_de_la_0055() -> None:
    tree = ast.parse(_MIGRATION.read_text(encoding="utf-8"))
    values = {
        node.target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value
    }
    assert values["down_revision"] == "0055_user_subject_digest"
