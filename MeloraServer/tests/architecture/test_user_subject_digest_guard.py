"""La función del disparador de la 0055 sigue la norma de las `SECURITY DEFINER`.

Estática, sobre el texto de la función. El comportamiento (cada rama, concurrencia) se ve contra la base real en las
pruebas de integración.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0055_user_subject_digest.py"
)
_TABLES = ("user_tombstone", "app_user")


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0055", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _function_sql() -> str:
    return _migration()._GUARD_FUNCTION


def test_search_path_es_pg_catalog_pg_temp_sin_public() -> None:
    paths = re.findall(r"SET search_path\s*=\s*([^\n]+)", _function_sql())
    assert paths == ["pg_catalog, pg_temp"]
    assert "public" not in paths[0]


def test_la_funcion_es_security_definer() -> None:
    assert "SECURITY DEFINER" in _function_sql()


def test_toda_referencia_a_tabla_va_calificada() -> None:
    body = _function_sql().split("$body$")[1]
    code = "\n".join(line.split("--")[0] for line in body.splitlines())
    # Los literales (mensajes de RAISE) pueden nombrar la tabla; no son referencias.
    code = re.sub(r"'[^']*'", "''", code)
    for table in _TABLES:
        unqualified = [m.start() for m in re.finditer(rf"(?<![\w.]){table}\b", code)]
        assert not unqualified, f"{table} sin calificar en: {code[unqualified[0] - 30 : unqualified[0] + 20]!r}"
    assert re.search(r"FROM\s+public\.user_tombstone\b", code)


def test_execute_se_retira_a_public() -> None:
    revoke = _migration()._REVOKE_EXECUTE
    assert re.fullmatch(r"REVOKE ALL ON FUNCTION public\.\w+\(\) FROM PUBLIC", revoke)
    assert _migration()._FUNCTION_NAME in revoke


def test_el_disparador_cubre_insert_y_update_de_las_dos_columnas() -> None:
    trigger = _migration()._CREATE_TRIGGER
    assert "BEFORE INSERT OR UPDATE OF subject_digest, digest_key_version ON public.app_user" in trigger


def test_los_sqlstate_son_distintos_y_estan_en_la_funcion() -> None:
    module = _migration()
    codes = {
        module.SQLSTATE_DIGEST_REQUIRED,
        module.SQLSTATE_DIGEST_IMMUTABLE,
        module.SQLSTATE_DIGEST_PARTIAL,
        module.SQLSTATE_DIGEST_TOMBSTONED,
    }
    assert len(codes) == 4
    used = set(re.findall(r"ERRCODE = '([0-9A-Z]{5})'", _function_sql()))
    assert used == codes
