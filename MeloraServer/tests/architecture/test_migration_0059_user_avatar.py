"""M24a-1b S3: la 0059 cuelga de la 0058, crea `user_avatar` con el mismo `file_key` que valida el codigo."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.media.avatar_key import AVATAR_FILE_KEY_PATTERN

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
_MIGRATION = _VERSIONS / "0059_user_avatar.py"


def test_la_0059_cuelga_de_la_0058() -> None:
    spec = importlib.util.spec_from_file_location("migration_0059", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0059_user_avatar"
    assert module.down_revision == "0058_app_user_email_optional"


def test_el_check_de_file_key_es_el_patron_que_usa_el_codigo() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    assert f'"file_key ~ \'{AVATAR_FILE_KEY_PATTERN}\'"' in source


def test_la_0059_restringe_el_tipo_y_solo_concede_al_rol_de_la_api() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")
    assert "content_type IN ('image/jpeg', 'image/png')" in source
    assert 'ondelete="CASCADE"' in source
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON user_avatar TO" in source
    assert "worker" not in source.split('"""', 2)[2]


def test_user_avatar_esta_entre_las_tablas_de_usuario() -> None:
    assert USER_SCOPED_TABLES["user_avatar"] == "user_id"
