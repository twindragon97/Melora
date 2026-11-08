"""M24a-5 S1a: la 0064 crea `delete_user_account` con las defensas de ADR-0039 §1 (leidas del fuente, sin base)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0064_delete_user_account.py"

#: Tablas que la funcion nombra; todas deben ir calificadas con `public.` (A1).
_TABLES = ("app_user", "audit_event", "user_tombstone", "security_journal_state", "security_journal_entry")

#: Segundo escritor del espejo del diario, admitido de forma NOMBRADA (el primero es `platform/security_journal`).
_JOURNAL_MIRROR_WRITER_MIGRATIONS = frozenset({"0064_delete_user_account.py"})


def _code() -> str:
    """Solo el codigo, sin el docstring."""
    return _MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2]


def _function_body() -> str:
    code = _code()
    body = code.split("AS $body$", 1)[1].split("$body$", 1)[0]
    # Sin comentarios SQL: nombran tablas y palabras clave que no son sentencias.
    return "\n".join(re.sub(r"--.*$", "", line) for line in body.splitlines())


def test_la_0064_cuelga_de_la_0063() -> None:
    spec = importlib.util.spec_from_file_location("migration_0064", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0064_delete_user_account"
    assert module.down_revision == "0063_credential_reset"


def test_search_path_sin_public_y_security_definer() -> None:
    code = _code()
    assert "SET search_path = pg_catalog, pg_temp" in code
    assert "search_path = pg_catalog, public" not in code
    assert "SECURITY DEFINER" in code


def test_toda_referencia_a_tabla_va_calificada_con_public() -> None:
    body = _function_body()
    unqualified = []
    for table in _TABLES:
        for match in re.finditer(rf"(?<![\w.]){table}\b", body):
            unqualified.append(f"{table}@{match.start()}")
    assert not unqualified, unqualified
    for table in _TABLES:
        assert f"public.{table}" in body


def test_execute_fuera_de_public_y_solo_para_el_rol_de_la_app() -> None:
    code = _code()
    assert "REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC" in code
    assert 'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"' in code
    assert code.count("GRANT EXECUTE") == 1
    assert "db_worker" not in code and "worker_role" not in code
    assert "TO PUBLIC" not in code.split("def downgrade()", 1)[0].replace(
        "'GRANT TEMPORARY ON DATABASE %I TO PUBLIC'", ""
    )


def test_el_contador_se_bloquea_despues_de_borrar_al_usuario() -> None:
    body = _function_body()
    delete_at = body.index("DELETE FROM public.app_user")
    lock_at = body.index("FROM public.security_journal_state AS s")
    assert body.index("FOR UPDATE", lock_at) > lock_at > delete_at
    # N5: ningun bloqueo del contador antes del borrado.
    assert "public.security_journal_state" not in body[:delete_at]


def test_el_actor_system_se_limita_al_rol_de_consola() -> None:
    body = _function_body()
    assert "session_user = '{owner_role}'" in body
    assert "e.actor_kind = 'user'" in body
    assert "current_user" not in body


def test_el_digest_se_lee_de_app_user_y_el_tombstone_no_se_reutiliza() -> None:
    body = _function_body()
    assert "p_digest" not in body
    assert "ON CONFLICT" not in body


def test_revoke_temporary_y_su_downgrade() -> None:
    code = _code()
    assert "REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC" in code
    downgrade = code.split("def downgrade()", 1)[1]
    assert "_GRANT_TEMPORARY" in downgrade
    assert downgrade.index("_GRANT_TEMPORARY") < downgrade.index("DROP FUNCTION")


def test_solo_la_0064_es_segundo_escritor_del_espejo_en_las_migraciones() -> None:
    writers = {
        path.name
        for path in _VERSIONS.glob("*.py")
        if "INSERT INTO public.security_journal_entry" in path.read_text(encoding="utf-8")
    }
    assert writers == _JOURNAL_MIRROR_WRITER_MIGRATIONS
