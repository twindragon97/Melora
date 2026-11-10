"""M24c-2 S3a: la 0067 anade `admin_paused_by`, acota el paralelismo a 1..4 y concede UPDATE por columna."""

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
    / "0067_queue_admin_writes.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0067", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _statements(function_name: str) -> list[str]:
    module = _load()
    emitted: list[str] = []

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            emitted.append(sql)

    module.op = _Op()
    getattr(module, function_name)()
    return emitted


def _index(statements: list[str], needle: str) -> int:
    matches = [i for i, s in enumerate(statements) if needle in s]
    assert len(matches) == 1, (needle, statements)
    return matches[0]


def test_la_0067_cuelga_de_la_0066() -> None:
    module: Any = _load()
    assert module.revision == "0067_queue_admin_writes"
    assert module.down_revision == "0066_scheduler_notify"


def test_la_columna_admin_paused_by_no_tiene_clave_foranea() -> None:
    statements = _statements("upgrade")
    add_column = statements[_index(statements, "ADD COLUMN admin_paused_by")]
    assert add_column.endswith("ADD COLUMN admin_paused_by uuid NULL")
    assert not any("REFERENCES" in s.upper() for s in statements)


def test_el_check_de_paused_by_exige_pausa_activa() -> None:
    statements = _statements("upgrade")
    check = statements[_index(statements, "ck_acquisition_scheduler_paused_by")]
    assert "CHECK (admin_paused_by IS NULL OR admin_paused_at IS NOT NULL)" in check


def test_el_recorte_va_antes_del_check_de_uno_a_cuatro() -> None:
    statements = _statements("upgrade")
    trim = _index(statements, "SET max_parallel_jobs = 4 WHERE max_parallel_jobs > 4")
    drop = _index(statements, "DROP CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs")
    add = _index(statements, "CHECK (max_parallel_jobs BETWEEN 1 AND 4)")
    assert trim < drop < add
    assert "ADD CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs" in statements[add]


def test_el_grant_cubre_exactamente_tres_columnas() -> None:
    statements = _statements("upgrade")
    grants = [s for s in statements if s.startswith("GRANT")]
    assert len(grants) == 1
    match = re.fullmatch(
        r"GRANT UPDATE \(([^)]*)\) ON public\.acquisition_scheduler TO melora_app", grants[0]
    )
    assert match, grants[0]
    columns = {column.strip() for column in match.group(1).split(",")}
    assert columns == {"admin_paused_at", "admin_paused_by", "max_parallel_jobs"}
    assert statements[-1] == grants[0]


def test_el_downgrade_revoca_y_restaura_el_check_de_uno_o_mas() -> None:
    statements = _statements("downgrade")
    revoke = _index(statements, "REVOKE UPDATE (admin_paused_at, admin_paused_by, max_parallel_jobs)")
    assert statements[revoke].endswith("ON public.acquisition_scheduler FROM melora_app")
    restore = _index(statements, "CHECK (max_parallel_jobs >= 1)")
    assert "ADD CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs" in statements[restore]
    assert revoke < restore
    drop_check = _index(statements, "DROP CONSTRAINT ck_acquisition_scheduler_paused_by")
    drop_column = _index(statements, "DROP COLUMN admin_paused_by")
    assert drop_check < drop_column
