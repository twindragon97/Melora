"""M24a-1a F4: la función del disparador de la 0057 sigue la norma de las `SECURITY DEFINER` y la 0057 retira el INSERT.

Estática, sobre el texto de la migración. El comportamiento se ve contra la base real en `test_migration_0057.py`.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0057_security_journal_grants.py"
_TABLES = ("security_journal_state",)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0057", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _function_sql() -> str:
    return _migration()._GUARD_FUNCTION


def test_la_0057_cuelga_de_la_0056() -> None:
    assert _migration().down_revision == "0056_security_journal"
    assert _migration().revision == "0057_security_journal_grants"


def test_search_path_es_pg_catalog_pg_temp_sin_public() -> None:
    paths = re.findall(r"SET search_path\s*=\s*([^\n]+)", _function_sql())
    assert paths == ["pg_catalog, pg_temp"]


def test_la_funcion_es_security_definer() -> None:
    assert "SECURITY DEFINER" in _function_sql()


def test_toda_referencia_a_tabla_va_calificada() -> None:
    body = _function_sql().split("$body$")[1]
    code = re.sub(r"'[^']*'", "''", "\n".join(line.split("--")[0] for line in body.splitlines()))
    for table in _TABLES:
        assert not re.search(rf"(?<![\w.]){table}\b", code)
    assert "public.security_journal_state" in _migration()._CREATE_TRIGGER


def test_execute_se_retira_a_public() -> None:
    revoke = _migration()._REVOKE_EXECUTE
    assert re.fullmatch(r"REVOKE ALL ON FUNCTION public\.\w+\(\) FROM PUBLIC", revoke)
    assert _migration()._FUNCTION_NAME in revoke


def test_el_disparador_es_before_update_de_cada_fila() -> None:
    trigger = _migration()._CREATE_TRIGGER
    assert "BEFORE UPDATE ON public.security_journal_state" in trigger
    assert "FOR EACH ROW" in trigger


def test_la_funcion_compara_contador_e_identidad_con_sus_sqlstate() -> None:
    module = _migration()
    sql = _function_sql()
    assert "NEW.journal_generation < OLD.journal_generation" in sql
    assert "NEW.instance_id IS DISTINCT FROM OLD.instance_id" in sql
    assert set(re.findall(r"ERRCODE = '([0-9A-Z]{5})'", sql)) == {
        module.SQLSTATE_GENERATION_DECREASED,
        module.SQLSTATE_STATE_IMMUTABLE,
    }
    assert module.SQLSTATE_GENERATION_DECREASED != module.SQLSTATE_STATE_IMMUTABLE


def test_la_0057_revoca_insert_y_el_downgrade_lo_devuelve() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    upgrade, downgrade = source.split("def downgrade()")
    assert re.search(r"REVOKE INSERT ON public\.security_journal_state FROM", upgrade)
    assert re.search(r"GRANT INSERT ON public\.security_journal_state TO", downgrade)
