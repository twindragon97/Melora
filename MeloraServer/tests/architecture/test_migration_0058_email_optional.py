"""M24a-1b S1: la 0058 cuelga de la 0057 y solo quita/pone `NOT NULL` en `app_user.email` (el indice unico es de la 0002)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0058_app_user_email_optional.py"


def test_la_0058_cuelga_de_la_0057() -> None:
    spec = importlib.util.spec_from_file_location("migration_0058", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0058_app_user_email_optional"
    assert module.down_revision == "0057_security_journal_grants"


def test_la_0058_solo_cambia_la_nulabilidad_de_email_y_no_toca_el_indice() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    assert "ALTER COLUMN email DROP NOT NULL" in source
    assert "ALTER COLUMN email SET NOT NULL" in source
    assert "CREATE UNIQUE INDEX" not in source and "DROP INDEX" not in source
