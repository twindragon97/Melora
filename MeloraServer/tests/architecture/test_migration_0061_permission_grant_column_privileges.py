"""M24a-2 auditoria F1: la 0061 deja a la API insertar solo (user_id, permission, created_at) en `user_permission_grant`."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0061_permission_grant_column_privileges.py"
_SERVICE = Path(__file__).resolve().parents[2] / "src" / "melora" / "identity" / "user_access_change.py"


def _executed_sql() -> dict[str, list[str]]:
    """Las sentencias `op.execute(...)` de cada funcion, en orden, con las llaves del f-string intactas."""
    tree = ast.parse(_MIGRATION.read_text(encoding="utf-8"))
    found: dict[str, list[str]] = {}
    for function in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        calls = [n for n in ast.walk(function) if isinstance(n, ast.Call) and ast.unparse(n.func) == "op.execute"]
        found[function.name] = [ast.unparse(call.args[0]) for call in sorted(calls, key=lambda c: c.lineno)]
    return found


def test_la_0061_cuelga_de_la_0060() -> None:
    spec = importlib.util.spec_from_file_location("migration_0061", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0061_permission_grant_column_privileges"
    assert module.down_revision == "0060_permission_grant_writes"


def test_upgrade_quita_el_insert_de_tabla_y_concede_solo_tres_columnas() -> None:
    upgrade = "\n".join(_executed_sql()["upgrade"])
    assert "REVOKE INSERT ON user_permission_grant FROM" in upgrade
    assert "GRANT INSERT (user_id, permission, created_at) ON user_permission_grant TO" in upgrade
    assert "granted" not in upgrade.split("GRANT INSERT (", 1)[1].split(")", 1)[0]
    assert "ALTER COLUMN granted SET DEFAULT false" in upgrade
    for forbidden in ("UPDATE", "ALL", "DELETE", "worker", "PUBLIC"):
        assert forbidden not in upgrade


def test_downgrade_devuelve_el_estado_de_la_0060() -> None:
    downgrade = "\n".join(_executed_sql()["downgrade"])
    assert "REVOKE INSERT (user_id, permission, created_at) ON user_permission_grant FROM" in downgrade
    assert "GRANT INSERT ON user_permission_grant TO" in downgrade
    assert "ALTER COLUMN granted DROP DEFAULT" in downgrade


def test_la_migracion_solo_toca_esa_tabla_y_no_concede_al_worker() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    assert source.count("op.execute(") == 6
    assert "worker" not in source.split('"""', 2)[2]


def test_el_insert_del_servicio_no_nombra_granted() -> None:
    tree = ast.parse(_SERVICE.read_text(encoding="utf-8"))
    inserts = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("INSERT INTO user_permission_grant")
    ]
    assert inserts, "el servicio ya no inserta retiradas"
    for statement in inserts:
        assert "granted" not in statement
        assert "(user_id, permission, created_at)" in statement
