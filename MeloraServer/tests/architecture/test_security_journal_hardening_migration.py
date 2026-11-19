"""M25 P1: la 0075 endurece el espejo del diario sin excepciones por rol y sigue la norma de las `SECURITY DEFINER`.

Estática, sobre el texto de la migración. El comportamiento se ve contra la base real en
`tests/integration/test_migration_0075_journal_hardening.py`.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0075_security_journal_hardening.py"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0075", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _functions() -> list[str]:
    module = _migration()
    return [module._STATE_GUARD_FUNCTION, module._ENTRY_INSERT_GUARD_FUNCTION, module._ENTRY_UPDATE_GUARD_FUNCTION]


def test_la_0075_cuelga_de_la_0074() -> None:
    module = _migration()
    assert module.revision == "0075_security_journal_hardening"
    assert module.down_revision == "0074_catalog_merge_artists"


def test_las_tres_funciones_siguen_la_norma_de_security_definer() -> None:
    for sql in _functions():
        assert "SECURITY DEFINER" in sql
        assert re.findall(r"SET search_path\s*=\s*([^\n]+)", sql) == ["pg_catalog, pg_temp"]


def test_toda_referencia_a_tabla_va_calificada() -> None:
    for sql in _functions():
        body = sql.split("$body$")[1]
        code = re.sub(r"'[^']*'", "''", body)
        assert not re.search(r"(?<![\w.])security_journal_(state|entry)\b", code)


def test_execute_se_retira_a_public() -> None:
    module = _migration()
    for revoke, name in (
        (module._REVOKE_EXECUTE_INSERT, module._ENTRY_INSERT_FUNCTION_NAME),
        (module._REVOKE_EXECUTE_UPDATE, module._ENTRY_UPDATE_FUNCTION_NAME),
    ):
        assert re.fullmatch(r"REVOKE ALL ON FUNCTION public\.\w+\(\) FROM PUBLIC", revoke)
        assert name in revoke


def test_los_disparadores_son_por_fila_y_del_momento_correcto() -> None:
    module = _migration()
    assert "BEFORE INSERT ON public.security_journal_entry" in module._CREATE_INSERT_TRIGGER
    assert "BEFORE UPDATE ON public.security_journal_entry" in module._CREATE_UPDATE_TRIGGER
    # Regresion: `UPDATE OF journaled_at` no se dispara si el SET no nombra esa columna (payload quedaba reescribible).
    assert "UPDATE OF" not in module._CREATE_UPDATE_TRIGGER
    for trigger in (module._CREATE_INSERT_TRIGGER, module._CREATE_UPDATE_TRIGGER):
        assert "FOR EACH ROW" in trigger


def test_el_contador_exige_mas_uno_y_conserva_el_descenso() -> None:
    sql = _migration()._STATE_GUARD_FUNCTION
    assert "NEW.journal_generation <> OLD.journal_generation + 1" in sql
    assert "NEW.journal_generation < OLD.journal_generation" in sql


def test_el_insert_exige_generacion_actual_y_pendiente_y_el_update_solo_null_a_valor() -> None:
    module = _migration()
    assert "NEW.journaled_at IS NOT NULL" in module._ENTRY_INSERT_GUARD_FUNCTION
    assert "NEW.generation IS DISTINCT FROM" in module._ENTRY_INSERT_GUARD_FUNCTION
    assert "OLD.journaled_at IS NOT NULL OR NEW.journaled_at IS NULL" in module._ENTRY_UPDATE_GUARD_FUNCTION


def test_el_update_compara_la_fila_entera_menos_journaled_at() -> None:
    sql = _migration()._ENTRY_UPDATE_GUARD_FUNCTION
    assert "to_jsonb(NEW) - 'journaled_at' IS DISTINCT FROM to_jsonb(OLD) - 'journaled_at'" in sql


def test_el_guarda_del_estado_conserva_la_inmutabilidad_de_id_e_instance_id() -> None:
    module = _migration()
    sql = module._STATE_GUARD_FUNCTION
    assert "NEW.id IS DISTINCT FROM OLD.id OR NEW.instance_id IS DISTINCT FROM OLD.instance_id" in sql
    assert f"ERRCODE = '{module.SQLSTATE_STATE_IMMUTABLE}'" in sql


def test_ninguna_funcion_distingue_por_rol() -> None:
    for sql in _functions():
        assert not re.search(r"current_user|session_user|pg_has_role|is_superuser", sql, re.IGNORECASE)


def test_los_sqlstate_son_distintos_y_estan_en_las_funciones() -> None:
    module = _migration()
    codes = {
        module.SQLSTATE_GENERATION_DECREASED,
        module.SQLSTATE_STATE_IMMUTABLE,
        module.SQLSTATE_GENERATION_NOT_PLUS_ONE,
        module.SQLSTATE_ENTRY_NOT_NEXT_PENDING,
        module.SQLSTATE_JOURNALED_AT_TRANSITION,
        module.SQLSTATE_ENTRY_OTHER_COLUMN_CHANGED,
    }
    assert len(codes) == 6
    used = {code for sql in _functions() for code in re.findall(r"ERRCODE = '([0-9A-Z]{5})'", sql)}
    assert used == codes
