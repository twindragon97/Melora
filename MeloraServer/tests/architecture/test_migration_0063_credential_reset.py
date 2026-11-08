"""M24a-4 S1a: la 0063 crea `credential_reset` con los CHECK, las FK, el indice de un token vivo y los permisos de ADR-0039 §3."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.identity.link_base import MAX_LINK_BASE_LENGTH

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0063_credential_reset.py"


def _code() -> str:
    """Solo el codigo, sin el docstring."""
    return _MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2]


def test_la_0063_cuelga_de_la_0062() -> None:
    spec = importlib.util.spec_from_file_location("migration_0063", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0063_credential_reset"
    assert module.down_revision == "0062_invitation"


def test_los_check_del_token() -> None:
    code = _code()
    assert "length(token_hash) = 32" in code
    assert "expires_at > created_at" in code
    assert "failed_attempts >= 0" in code
    assert f"length(link_base_url) <= {MAX_LINK_BASE_LENGTH}" in code


def test_las_dos_fk_a_app_user_cascadean() -> None:
    code = _code()
    assert code.count('sa.ForeignKey("app_user.id", ondelete="CASCADE")') == 2
    assert "RESTRICT" not in code and "SET NULL" not in code


def test_un_solo_token_vivo_por_usuario() -> None:
    code = _code()
    assert 'postgresql_where=sa.text("revoked_at IS NULL AND used_at IS NULL")' in code
    assert "unique=True" in code


def test_los_permisos_son_exactos() -> None:
    code = _code()
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON credential_reset TO \"{app_role}\"" in code
    assert "GRANT SELECT, DELETE ON credential_reset TO \"{worker_role}\"" in code
    assert code.count("GRANT ") == 2


def test_el_downgrade_borra_indices_y_tabla() -> None:
    downgrade = _code().split("def downgrade()", 1)[1]
    for name in (
        "uq_credential_reset_one_live_per_user",
        "ix_credential_reset_expires_at",
        "ix_credential_reset_created_by_user_id",
        "ix_credential_reset_user_id",
    ):
        assert name in downgrade
    assert 'op.drop_table("credential_reset")' in downgrade


def test_credential_reset_esta_entre_las_tablas_de_usuario() -> None:
    assert USER_SCOPED_TABLES["credential_reset"] == "user_id"
