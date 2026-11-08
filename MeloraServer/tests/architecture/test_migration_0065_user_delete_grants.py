"""M24a-5: la 0065 concede DELETE a `melora_app` sobre seis tablas, y a nadie mas."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Any

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0065_user_delete_grants.py"
)

_EXPECTED = {
    "job_requester",
    "user_scheduler_state",
    "listen",
    "playlist",
    "personalization_settings",
    "recommendation_item",
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0065", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _statements(function_name: str) -> list[str]:
    """Ejecuta upgrade/downgrade con `op.execute` y el rol sustituidos y devuelve el SQL emitido."""
    module = _load()
    emitted: list[str] = []

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            emitted.append(sql)

    class _Db:
        user = "melora_app"

    class _Settings:
        db_app = _Db()

    module.op = _Op()
    module.load_settings = lambda: _Settings()
    getattr(module, function_name)()
    return emitted


def _tables(statements: list[str], pattern: str) -> set[str]:
    found: set[str] = set()
    for statement in statements:
        match = re.fullmatch(pattern, statement)
        assert match, statement
        found.add(match.group(1))
    return found


def test_la_0065_cuelga_de_la_0064() -> None:
    module: Any = _load()
    assert module.revision == "0065_user_delete_grants"
    assert module.down_revision == "0064_delete_user_account"


def test_upgrade_concede_delete_exactamente_a_las_seis_tablas() -> None:
    statements = _statements("upgrade")
    assert len(statements) == len(_EXPECTED)
    granted = _tables(statements, r'GRANT DELETE ON public\.(\w+) TO "melora_app"')
    assert granted == _EXPECTED


def test_nada_para_worker_ni_public_ni_otros_privilegios() -> None:
    code = _MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2]
    assert "PUBLIC" not in code
    assert "worker" not in code.lower()
    assert "ALL" not in code
    for statement in _statements("upgrade") + _statements("downgrade"):
        assert " DELETE ON " in statement
        for other in ("INSERT", "UPDATE", "SELECT", "TRUNCATE"):
            assert other not in statement


def test_downgrade_revoca_las_mismas_seis() -> None:
    revoked = _tables(_statements("downgrade"), r'REVOKE DELETE ON public\.(\w+) FROM "melora_app"')
    assert revoked == _EXPECTED
