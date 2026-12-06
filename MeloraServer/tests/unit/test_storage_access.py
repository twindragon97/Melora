"""Comprobación de acceso a las carpetas de datos y su uso en los arranques."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.entrypoints import api_entrypoint, worker_entrypoint
from melora.platform import storage_access
from melora.platform.storage_access import (
    StorageAccessError,
    backup_volume_warning,
    check_readable_dir,
    check_writable_dir,
    set_backup_volume_warning,
)


@pytest.fixture(autouse=True)
def _reset_warning():
    set_backup_volume_warning(None)
    yield
    set_backup_volume_warning(None)


@pytest.fixture
def simulated_ids(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getegid", lambda: 1001, raising=False)


def _deny_creating_files(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(storage_access.os, "open", refuse)


def test_all_good(tmp_path):
    check_readable_dir(tmp_path)
    check_writable_dir(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_missing_directory_says_it_does_not_exist(tmp_path, simulated_ids):
    missing = tmp_path / "nope"
    with pytest.raises(StorageAccessError, match="no existe") as info:
        check_readable_dir(missing)
    assert str(missing) in str(info.value)
    assert "chown 1000:1001" in str(info.value)


def test_not_writable_names_path_owner_and_both_fixes(tmp_path, monkeypatch, simulated_ids):
    message = _fail_writing_with_owner(tmp_path, monkeypatch, 1234, 5678)
    assert "PUID=1234" in message
    assert str(tmp_path) in message
    assert "PGID=" in message
    assert "chown 1000:1001 <carpeta del anfitrión montada en" in message
    assert "modo" in message


def _fail_writing_with_owner(tmp_path, monkeypatch, uid: int, gid: int) -> str:
    _deny_creating_files(monkeypatch)
    fake_status = SimpleNamespace(st_uid=uid, st_gid=gid, st_mode=0o40755)
    real_stat = os.stat

    def stat_with_fake_owner(path, *args, **kwargs):
        return fake_status if path == tmp_path else real_stat(path, *args, **kwargs)

    monkeypatch.setattr(storage_access.os, "stat", stat_with_fake_owner)
    with pytest.raises(StorageAccessError, match="escribir en") as info:
        check_writable_dir(tmp_path)
    return str(info.value)


@pytest.mark.parametrize("owner", [(0, 0), (0, 1001), (1000, 0)])
def test_root_owned_folder_does_not_suggest_puid_zero(tmp_path, monkeypatch, simulated_ids, owner):
    message = _fail_writing_with_owner(tmp_path, monkeypatch, *owner)
    assert "PUID=" not in message
    assert "PGID=" not in message
    assert "Opción" not in message
    assert "Arreglo, en el anfitrión: chown 1000:1001 <carpeta del anfitrión montada en" in message


def test_non_root_owned_folder_keeps_both_options(tmp_path, monkeypatch, simulated_ids):
    message = _fail_writing_with_owner(tmp_path, monkeypatch, 1234, 5678)
    assert "Opción 1, en el compose: PUID=1234 PGID=5678. Opción 2, en el anfitrión: chown 1000:1001 " in message


def test_readable_but_not_writable(tmp_path, monkeypatch):
    _deny_creating_files(monkeypatch)
    check_readable_dir(tmp_path)
    with pytest.raises(StorageAccessError, match="escribir en"):
        check_writable_dir(tmp_path)


def test_not_readable(tmp_path, monkeypatch):
    def refuse(_path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(storage_access.os, "listdir", refuse)
    with pytest.raises(StorageAccessError, match="leer"):
        check_readable_dir(tmp_path)


def _stub_rest_of_api(monkeypatch):
    prepared = []

    async def fake_prepare(settings):
        prepared.append(settings)
        raise RuntimeError("stop here")

    monkeypatch.setattr(api_entrypoint, "_prepare", fake_prepare)
    return prepared


def test_api_does_not_serve_when_media_fails(monkeypatch, caplog):
    prepared = _stub_rest_of_api(monkeypatch)

    def fail_media(path):
        raise StorageAccessError(f"No se puede leer {path} PUID=1")

    monkeypatch.setattr(api_entrypoint, "check_readable_dir", fail_media)
    monkeypatch.setattr(api_entrypoint, "check_writable_dir", lambda path: None)
    with caplog.at_level(logging.ERROR):
        code = api_entrypoint.run(object())
    assert code == 1
    assert prepared == []
    assert "PUID=1" in caplog.text


def test_api_starts_when_only_backups_fail_and_keeps_the_warning(monkeypatch, caplog):
    prepared = _stub_rest_of_api(monkeypatch)
    monkeypatch.setattr(api_entrypoint, "check_readable_dir", lambda path: None)

    def fail_backups(path):
        raise StorageAccessError(f"No se puede escribir en {path} PUID=7")

    monkeypatch.setattr(api_entrypoint, "check_writable_dir", fail_backups)
    with caplog.at_level(logging.WARNING):
        api_entrypoint.run(object())
    assert len(prepared) == 1
    assert "PUID=7" in (backup_volume_warning() or "")
    assert "PUID=7" in caplog.text


def test_api_clears_the_warning_when_backups_are_fine(monkeypatch):
    _stub_rest_of_api(monkeypatch)
    set_backup_volume_warning("viejo")
    monkeypatch.setattr(api_entrypoint, "check_readable_dir", lambda path: None)
    monkeypatch.setattr(api_entrypoint, "check_writable_dir", lambda path: None)
    api_entrypoint.run(object())
    assert backup_volume_warning() is None


def test_worker_exits_when_media_is_not_writable(monkeypatch):
    started = []

    async def fake_loop(settings):
        started.append(settings)

    def fail(path):
        raise StorageAccessError("PUID=3")

    monkeypatch.setattr(worker_entrypoint, "check_writable_dir", fail)
    monkeypatch.setattr(worker_entrypoint, "run_worker_loop", fake_loop)
    assert worker_entrypoint.run(object()) == 1
    assert started == []


def test_worker_runs_when_media_is_writable(monkeypatch):
    started = []

    async def fake_loop(settings):
        started.append(settings)

    monkeypatch.setattr(worker_entrypoint, "check_writable_dir", lambda path: None)
    monkeypatch.setattr(worker_entrypoint, "run_worker_loop", fake_loop)
    assert worker_entrypoint.run(object()) == 0
    assert len(started) == 1


def test_probe_file_is_removed(tmp_path: Path):
    check_writable_dir(tmp_path)
    assert not any(tmp_path.iterdir())
