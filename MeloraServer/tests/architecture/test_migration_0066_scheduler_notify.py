"""M24c-1b S2a: la 0066 avisa por `melora_scheduler` solo cuando cambian las cinco columnas de admin."""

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
    / "0066_scheduler_notify.py"
)

_EXPECTED_COLUMNS = {
    "admin_paused_at",
    "max_parallel_jobs",
    "brake_level",
    "brake_until",
    "brake_reason",
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0066", _MIGRATION)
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


def _trigger_statement() -> str:
    triggers = [s for s in _statements("upgrade") if s.startswith("CREATE TRIGGER")]
    assert len(triggers) == 1
    return triggers[0]


def test_la_0066_cuelga_de_la_0065() -> None:
    module: Any = _load()
    assert module.revision == "0066_scheduler_notify"
    assert module.down_revision == "0065_user_delete_grants"


def test_el_when_nombra_exactamente_las_cinco_columnas() -> None:
    trigger = _trigger_statement()
    when = re.search(r"WHEN \((.*)\) EXECUTE FUNCTION", trigger)
    assert when, trigger
    pairs = re.findall(r"OLD\.(\w+) IS DISTINCT FROM NEW\.(\w+)", when.group(1))
    assert all(old == new for old, new in pairs)
    assert {old for old, _ in pairs} == _EXPECTED_COLUMNS
    assert len(pairs) == len(_EXPECTED_COLUMNS)
    # Solo `IS DISTINCT FROM` unidos por OR: nada mas en la condicion.
    leftover = re.sub(r"OLD\.\w+ IS DISTINCT FROM NEW\.\w+", "", when.group(1)).replace(" OR ", "").strip()
    assert leftover == ""


def test_el_disparador_es_after_update_por_fila_sobre_el_planificador() -> None:
    trigger = _trigger_statement()
    assert "AFTER UPDATE ON public.acquisition_scheduler FOR EACH ROW" in trigger
    assert "tr_acquisition_scheduler_notify" in trigger
    assert "INSERT" not in trigger and "DELETE" not in trigger


def test_la_funcion_avisa_sin_carga_y_no_es_definer() -> None:
    function_sql = _load()._FUNCTION_SQL
    assert "pg_catalog.pg_notify('melora_scheduler', '')" in function_sql
    assert "SECURITY DEFINER" not in function_sql
    assert "SET search_path = pg_catalog, pg_temp" in function_sql
    assert any(
        s == "REVOKE ALL ON FUNCTION public.melora_scheduler_notify() FROM PUBLIC"
        for s in _statements("upgrade")
    )


def test_downgrade_quita_disparador_y_funcion_en_ese_orden() -> None:
    assert _statements("downgrade") == [
        "DROP TRIGGER tr_acquisition_scheduler_notify ON public.acquisition_scheduler",
        "DROP FUNCTION public.melora_scheduler_notify()",
    ]
