"""M24a-2 S4: la 0060 cuelga de la 0059 y solo concede INSERT/DELETE sobre `user_permission_grant` al rol de la API."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0060_permission_grant_writes.py"


def _executed_sql() -> dict[str, str]:
    """Las sentencias `op.execute(f"...")` de cada funcion, con las llaves del f-string intactas."""
    tree = ast.parse(_MIGRATION.read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for function in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(function):
            if isinstance(node, ast.JoinedStr):
                found[function.name] = ast.unparse(node)
    return found


def test_la_0060_cuelga_de_la_0059() -> None:
    spec = importlib.util.spec_from_file_location("migration_0060", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0060_permission_grant_writes"
    assert module.down_revision == "0059_user_avatar"


def test_upgrade_concede_solo_insert_y_delete_al_rol_de_la_api() -> None:
    upgrade = _executed_sql()["upgrade"]
    assert "GRANT INSERT, DELETE ON user_permission_grant TO" in upgrade
    assert "{app_role}" in upgrade
    for forbidden in ("UPDATE", "ALL", "audit_event", "user_tombstone", "worker", "PUBLIC"):
        assert forbidden not in upgrade


def test_downgrade_revoca_lo_mismo_al_mismo_rol() -> None:
    downgrade = _executed_sql()["downgrade"]
    assert "REVOKE INSERT, DELETE ON user_permission_grant FROM" in downgrade
    assert "{app_role}" in downgrade


def test_la_migracion_no_toca_nada_mas_que_esa_tabla() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    assert source.count("op.execute(") == 2
    assert "worker" not in source.split('"""', 2)[2]
