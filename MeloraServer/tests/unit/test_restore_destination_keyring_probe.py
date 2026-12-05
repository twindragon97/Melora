"""La valoracion del destino de `melora restore` no puede crear una clave maestra."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.backup import new_instance_assessment
from melora.entrypoints import cli
from melora.platform import config as config_module
from melora.platform.config import KeyringSettings


def test_valorar_el_destino_sin_clave_no_crea_ningun_fichero_de_clave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_directory = tmp_path / "keyring"
    key_directory.mkdir()
    settings = KeyringSettings(
        secret_key_file=None, inline_secret_key=None, default_key_file=key_directory / "melora-clave-maestra.key"
    )
    seen: dict[str, Any] = {}

    def fake_assess(**kwargs: Any) -> str:
        seen.update(kwargs)
        return "valoracion"

    monkeypatch.setattr(config_module, "load_keyring_settings", lambda: settings)
    monkeypatch.setattr(config_module, "security_journal_directory", lambda: tmp_path / "journal")
    monkeypatch.setattr(config_module, "security_journal_checkpoint_directory", lambda: tmp_path / "checkpoint")
    monkeypatch.setattr(new_instance_assessment, "assess_new_instance", fake_assess)

    destination_settings = SimpleNamespace(backup_dir=str(tmp_path / "backups"))
    result = cli._assess_restore_destination(destination_settings, tmp_path, "copy-instance")  # type: ignore[arg-type]

    assert result == "valoracion"
    assert seen["backup_root"] == tmp_path / "backups"
    assert seen["keyring"] is None
    assert list(key_directory.iterdir()) == []
