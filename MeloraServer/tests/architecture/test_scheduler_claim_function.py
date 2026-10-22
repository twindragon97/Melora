"""M15 S2b: la reclamación de la 0037 siguen la plantilla de 0033.

Estática, sobre el texto de la migración: que existan, sean `SECURITY DEFINER` con
`search_path` fijo, quiten `EXECUTE` a `PUBLIC`, lo concedan **sólo** a
`melora_worker` y no usen SQL dinámico. El comportamiento (propietario real,
`has_function_privilege`, el freno) se ve contra `melora_ci` en la prueba de
integración S2-IT1.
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
    / "0037_download_scheduler_claim.py"
)
_FUNCTIONS = ("melora_claim_jobs",)


def _source() -> str:
    return _MIGRATION.read_text(encoding="utf-8")


def _function_body(source: str, name: str) -> str:
    match = re.search(
        rf"CREATE FUNCTION public\.{name}\(.*?\$body\$\n(.*?)\$body\$", source, re.DOTALL
    )
    assert match, f"{name} no se crea en la 0037"
    return match.group(1)


def test_la_funcion_es_definer_con_search_path_fijo() -> None:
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
    assert "REVOKE ALL ON FUNCTION {_CLAIM_JOBS_SIGNATURE} FROM PUBLIC" in source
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
        for table in ("acquisition_job", "acquisition_scheduler", "job_attempt", "job_requester", "user_scheduler_state"):
            for match in re.finditer(rf"(?<![\w.]){table}\b", body):
                line = body[: match.start()].rsplit("\n", 1)[-1] + body[match.start() :].split("\n")[0]
                # Sólo los comentarios pueden nombrar una tabla sin cualificar.
                assert f"public.{table}" in line or "--" in line, line


def test_solo_usa_los_sqlstate_del_adr_y_el_propio_de_la_migracion() -> None:
    source = _source()
    body = _function_body(source, "melora_claim_jobs")
    used = set(re.findall(r"ERRCODE = '([0-9A-Z]{5})'", body))
    assert used == {"22023", "MLR01", "MLR09"}
    assert "ERRCODE = 'MLR06'" in source  # la comprobación de la migración
    assert "ERRCODE = 'MLR04'" not in source and "ERRCODE = 'MLR05'" not in source


def test_el_job_y_las_solicitudes_se_bloquean_sin_esperar() -> None:
    body = _function_body(_source(), "melora_claim_jobs")
    assert "FOR SHARE NOWAIT" in body
    assert "FOR UPDATE NOWAIT" in body
    assert "SKIP LOCKED" in body
    assert "pg_advisory_xact_lock(4, 0)" in body
