"""M24a-3 S1b: la 0062 crea `invitation` con los CHECK, las FK y los permisos que fija ADR-0039 §2."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.identity.link_base import MAX_LINK_BASE_LENGTH

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0062_invitation.py"


def _code() -> str:
    """Solo el codigo, sin el docstring (que menciona `owner` y el worker)."""
    return _MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2]


def test_la_0062_cuelga_de_la_0061() -> None:
    spec = importlib.util.spec_from_file_location("migration_0062", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0062_invitation"
    assert module.down_revision == "0061_grant_column_privileges"


def test_el_rol_ofrecido_es_listener_o_admin_y_nunca_owner() -> None:
    code = _code()
    assert "offered_role IN ('listener', 'admin')" in code
    assert "owner" not in code


def test_los_usos_nunca_superan_el_maximo() -> None:
    code = _code()
    assert "uses >= 0 AND uses <= max_uses" in code
    assert "max_uses >= 1" in code
    assert "expires_at > created_at" in code
    assert "length(code_hash) = 32" in code


def test_el_limite_de_link_base_es_el_del_codigo() -> None:
    assert f"length(link_base_url) <= {MAX_LINK_BASE_LENGTH}" in _code()


def test_las_dos_fk_a_app_user_cascadean() -> None:
    code = _code()
    assert code.count('sa.ForeignKey("app_user.id", ondelete="CASCADE")') == 2
    assert "RESTRICT" not in code and "SET NULL" not in code


def test_los_permisos_son_exactos() -> None:
    code = _code()
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON invitation TO \"{app_role}\"" in code
    assert "GRANT SELECT, DELETE ON invitation TO \"{worker_role}\"" in code
    assert code.count("GRANT ") == 2


def test_el_downgrade_borra_indices_y_tabla() -> None:
    downgrade = _code().split("def downgrade()", 1)[1]
    assert "ix_invitation_expires_at" in downgrade
    assert "ix_invitation_created_by_user_id" in downgrade
    assert 'op.drop_table("invitation")' in downgrade


def test_invitation_no_esta_entre_las_tablas_de_usuario() -> None:
    # Excepcion de ADR-0039 §2: no tiene columna `user_id` (dos FK con otros nombres).
    assert "invitation" not in USER_SCOPED_TABLES
