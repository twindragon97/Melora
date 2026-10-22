"""M15 S2a: las funciones de informe y latido de la 0036 siguen la plantilla de 0033.

Estática, sobre el texto de la migración: que existan, sean `SECURITY DEFINER` con
`search_path` fijo, quiten `EXECUTE` a `PUBLIC`, lo concedan **sólo** a
`melora_worker` y no usen SQL dinámico. El comportamiento (propietario real,
`has_function_privilege`, el freno) se ve contra `melora_ci` en la prueba de
integración S2-IT2.
"""

from __future__ import annotations

import re
from pathlib import Path

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0036_download_scheduler_report.py"
)
_FUNCTIONS = ("melora_renew_lease", "melora_scheduler_report")


def _source() -> str:
    return _MIGRATION.read_text(encoding="utf-8")


def _function_body(source: str, name: str) -> str:
    match = re.search(
        rf"CREATE FUNCTION public\.{name}\(.*?\$body\$\n(.*?)\$body\$", source, re.DOTALL
    )
    assert match, f"{name} no se crea en la 0036"
    return match.group(1)


def test_las_dos_funciones_son_definer_con_search_path_fijo() -> None:
    source = _source()
    for name in _FUNCTIONS:
        header = re.search(
            rf"CREATE FUNCTION public\.{name}\((.*?)\$body\$", source, re.DOTALL
        )
        assert header, name
        assert "SECURITY DEFINER" in header.group(1), name
        assert "SET search_path = pg_catalog, pg_temp" in header.group(1), name
        assert "SET lock_timeout = '5s'" in header.group(1), name


def test_execute_se_retira_a_public_y_se_concede_solo_al_worker() -> None:
    source = _source()
    assert "REVOKE ALL ON FUNCTION {signature} FROM PUBLIC" in source
    grants = re.findall(r"GRANT\s+\w+[^\n]*TO [^\n]*", source)
    assert grants, "la migración no concede EXECUTE"
    for grant in grants:
        assert grant.startswith("GRANT EXECUTE ON FUNCTION"), grant
        assert '"{worker_role}"' in grant, grant
    assert "app_role" not in " ".join(grants)
    assert "PUBLIC" not in " ".join(grants)


def test_la_migracion_comprueba_propietario_no_superusuario() -> None:
    assert "rolsuper" in _source()


def test_ninguna_funcion_usa_sql_dinamico_ni_interpola_en_raise() -> None:
    source = _source()
    for name in _FUNCTIONS:
        body = _function_body(source, name)
        assert not re.search(r"\bEXECUTE\b", body), name
        for raise_statement in re.findall(r"RAISE EXCEPTION[^;]*;", body):
            assert "%" not in raise_statement, raise_statement
            assert "p_" not in raise_statement.split("USING")[0], raise_statement


def test_ninguna_funcion_deja_sentencias_sin_cualificar() -> None:
    source = _source()
    for name in _FUNCTIONS:
        body = _function_body(source, name)
        for table in ("acquisition_job", "acquisition_scheduler", "job_attempt", "job_requester"):
            for match in re.finditer(rf"(?<![\w.]){table}\b", body):
                line = body[: match.start()].rsplit("\n", 1)[-1] + body[match.start() :].split("\n")[0]
                # Sólo los comentarios pueden nombrar una tabla sin cualificar.
                assert f"public.{table}" in line or "--" in line, line
