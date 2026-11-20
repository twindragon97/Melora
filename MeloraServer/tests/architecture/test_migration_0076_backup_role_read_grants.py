"""M25 P2: la 0076 concede a `melora_backup` solo lectura, sobre lo existente y sobre lo futuro.

La prueba de integracion de los permisos no vuelve a ejecutar la migracion (`melora_ci` ya esta en cabeza), asi
que no detecta que se borre una sentencia. Esta lee el fuente: es la red que falta, y no necesita base.
"""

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
    / "0076_backup_role_read_grants.py"
)

_PRIVILEGIOS_DE_ESCRITURA_O_AJENOS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "TRIGGER",
    "REFERENCES",
    "USAGE",
    "EXECUTE",
    "ALL PRIVILEGES",
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0076", _MIGRATION)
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


def _normalized(function_name: str) -> list[str]:
    """Sin distinguir mayusculas y con los espacios colapsados, para que un reformateo no la rompa."""
    return [re.sub(r"\s+", " ", sql).strip().upper() for sql in _statements(function_name)]


def test_la_0076_cuelga_de_la_0075() -> None:
    module: Any = _load()
    assert module.revision == "0076_backup_role_read_grants"
    assert module.down_revision == "0075_security_journal_hardening"


def test_el_upgrade_concede_select_sobre_lo_existente_y_lo_futuro() -> None:
    emitted = _normalized("upgrade")
    esperadas = [
        "GRANT SELECT ON ALL TABLES IN SCHEMA PUBLIC TO MELORA_BACKUP",
        "GRANT SELECT ON ALL SEQUENCES IN SCHEMA PUBLIC TO MELORA_BACKUP",
        "ALTER DEFAULT PRIVILEGES FOR ROLE MELORA_OWNER IN SCHEMA PUBLIC GRANT SELECT ON TABLES TO MELORA_BACKUP",
        "ALTER DEFAULT PRIVILEGES FOR ROLE MELORA_OWNER IN SCHEMA PUBLIC GRANT SELECT ON SEQUENCES TO MELORA_BACKUP",
    ]
    for sentencia in esperadas:
        assert sentencia in emitted, f"falta en upgrade: {sentencia}"


def test_el_upgrade_no_concede_nada_que_no_sea_select() -> None:
    for sentencia in _normalized("upgrade"):
        for privilegio in _PRIVILEGIOS_DE_ESCRITURA_O_AJENOS:
            assert not re.search(rf"\b{privilegio}\b", sentencia), (
                f"melora_backup es de solo lectura; `{privilegio}` aparece en: {sentencia}"
            )


def test_el_downgrade_revoca_las_cuatro_incluidos_los_privilegios_por_omision() -> None:
    emitted = _normalized("downgrade")
    esperadas = [
        "REVOKE SELECT ON ALL TABLES IN SCHEMA PUBLIC FROM MELORA_BACKUP",
        "REVOKE SELECT ON ALL SEQUENCES IN SCHEMA PUBLIC FROM MELORA_BACKUP",
        "ALTER DEFAULT PRIVILEGES FOR ROLE MELORA_OWNER IN SCHEMA PUBLIC REVOKE SELECT ON TABLES FROM MELORA_BACKUP",
        "ALTER DEFAULT PRIVILEGES FOR ROLE MELORA_OWNER IN SCHEMA PUBLIC REVOKE SELECT ON SEQUENCES FROM MELORA_BACKUP",
    ]
    for sentencia in esperadas:
        assert sentencia in emitted, f"falta en downgrade: {sentencia}"
