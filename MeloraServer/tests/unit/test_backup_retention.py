"""Retencion de copias (`purge_old_backups`): solo contra `tmp_path`, sin base."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from melora.backup.backup_pass import BackupPassStatus, run_backup_pass
from melora.backup.manifest import (
    MANIFEST_FILE_NAME,
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    write_manifest_atomically,
)
from melora.backup.retention import (
    PURGING_SUFFIX,
    RETAINED_BACKUP_COUNT,
    latest_good_backup,
    purge_old_backups,
)
from tests.unit.test_backup_pass import _FakeConnection, _FakeEngine


def _stamp(day: int) -> str:
    return f"202611{day:02d}T030000Z"


def _make_backup(instance_dir: Path, name: str, *, valid: bool = True) -> Path:
    directory = instance_dir / name
    (directory / "media").mkdir(parents=True)
    (directory / "database.dump").write_bytes(b"PGDMP-fake")
    (directory / "media" / "a.bin").write_bytes(b"audio")
    if valid:
        manifest = BackupManifest(
            instance_id="inst",
            started_at="2026-11-01T03:00:00Z",
            finished_at="2026-11-01T03:01:00Z",
            database=DatabaseSection("database.dump", "custom", "0" * 64, 10, "0076", 1, "17", "17"),
            keyring=KeyringSection((1,), (1,)),
        )
        write_manifest_atomically(directory, manifest)
    else:
        (directory / MANIFEST_FILE_NAME).write_text("{no es json", encoding="utf-8")
    return directory


def _names(instance_dir: Path) -> set[str]:
    return {entry.name for entry in instance_dir.iterdir()}


def test_latest_good_backup_is_the_newest_valid_one_and_none_when_there_is_none(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    instance_dir.mkdir()
    assert latest_good_backup(instance_dir) is None

    _make_backup(instance_dir, _stamp(3))
    newest = _make_backup(instance_dir, _stamp(5))
    _make_backup(instance_dir, _stamp(9), valid=False)
    (instance_dir / f"{_stamp(10)}.partial").mkdir()

    assert latest_good_backup(instance_dir) == newest


def test_the_retained_count_is_seven() -> None:
    assert RETAINED_BACKUP_COUNT == 7


def test_seven_or_fewer_good_backups_delete_nothing(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    result = purge_old_backups(created[-1])
    assert result.purged == () and result.failed == ()
    assert _names(instance_dir) == {path.name for path in created}


def test_the_oldest_surplus_good_backups_are_purged(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 11)]
    result = purge_old_backups(created[-1])
    assert set(result.purged) == {_stamp(1), _stamp(2), _stamp(3)}
    assert _names(instance_dir) == {_stamp(day) for day in range(4, 11)}


def test_unreadable_partial_and_foreign_entries_do_not_count_and_are_not_deleted(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(10, 18)]  # 8 buenas
    _make_backup(instance_dir, _stamp(2), valid=False)
    _make_backup(instance_dir, _stamp(3) + ".partial")
    (instance_dir / "notas").mkdir()
    result = purge_old_backups(created[-1])
    assert result.purged == (_stamp(10),)
    assert _names(instance_dir) == {
        *(_stamp(day) for day in range(11, 18)),
        _stamp(2),
        _stamp(3) + ".partial",
        "notas",
    }


def test_another_instance_is_never_touched(tmp_path: Path) -> None:
    mine = tmp_path / "inst"
    other = tmp_path / "other"
    for day in range(1, 11):
        _make_backup(other, _stamp(day))
    created = [_make_backup(mine, _stamp(day)) for day in range(1, 10)]
    purge_old_backups(created[-1])
    assert len(_names(other)) == 10
    assert len(_names(mine)) == 7


def test_the_new_backup_is_never_deleted_even_if_its_name_looks_old(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    for day in range(10, 18):
        _make_backup(instance_dir, _stamp(day))
    new = _make_backup(instance_dir, _stamp(1))  # reloj atrasado: parece la mas antigua
    result = purge_old_backups(new)
    assert new.exists()
    assert _stamp(1) not in result.purged


def test_an_interrupted_delete_never_leaves_a_directory_without_the_purging_suffix(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 9)]  # sobra la 1
    victim = _stamp(1)

    def interrupted_remove(directory: Path) -> None:
        # Borra la mitad y se interrumpe: el estado en disco es el de un proceso muerto a mitad.
        (directory / "media" / "a.bin").unlink()
        raise OSError("interrumpido")

    result = purge_old_backups(created[-1], remove_tree=interrupted_remove)
    assert result.failed == (victim + PURGING_SUFFIX,)
    assert victim not in _names(instance_dir)  # el nombre final ya no existe: no puede pasar por copia buena
    assert victim + PURGING_SUFFIX in _names(instance_dir)

    # Una pasada posterior termina el borrado, aunque ya no sobre ninguna copia buena.
    again = purge_old_backups(created[-1])
    assert again.failed == ()
    assert victim + PURGING_SUFFIX not in _names(instance_dir)
    assert len(_names(instance_dir)) == 7


def test_purging_leftovers_are_not_counted_as_good_backups(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 8)]
    # Copia valida a medias renombrada: su manifiesto sigue ahi, pero no debe contar.
    leftover = _make_backup(instance_dir, _stamp(20) + PURGING_SUFFIX)
    result = purge_old_backups(created[-1], remove_tree=lambda directory: None)
    assert result.kept == tuple(_stamp(day) for day in range(7, 0, -1))
    assert result.purged == ()
    assert leftover.exists()  # remove_tree de prueba no borra: solo se comprueba que se intento y no conto


@pytest.mark.skipif(os.name == "nt", reason="los enlaces simbolicos exigen privilegios en Windows")
def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("x")
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(2, 10)]
    os.symlink(outside, instance_dir / _stamp(1))
    purge_old_backups(created[-1])
    assert (outside / "precious").exists()
    assert (instance_dir / _stamp(1)).is_symlink()


def test_hard_links_survive_the_purge_of_the_oldest_backup(tmp_path: Path) -> None:
    instance_dir = tmp_path / "inst"
    created = [_make_backup(instance_dir, _stamp(day)) for day in range(1, 9)]
    os.link(created[0] / "media" / "a.bin", created[-1] / "media" / "linked.bin")
    purge_old_backups(created[-1])
    assert (created[-1] / "media" / "linked.bin").read_bytes() == b"audio"


class _PassBackup:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.manifest = None


def _pass_with(directory: Path, purge: object, *, backup_error: BaseException | None = None) -> object:
    async def create_backup(settings: object, keyring: object, **_options: object) -> _PassBackup:
        if backup_error is not None:
            raise backup_error
        return _PassBackup(directory)

    return run_backup_pass(
        _FakeEngine(_FakeConnection(acquired=True)),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        create_backup=create_backup,  # type: ignore[arg-type]
        purge=purge,  # type: ignore[arg-type]
    )


async def test_the_pass_purges_after_the_new_backup_is_done(tmp_path: Path) -> None:
    calls: list[Path] = []
    outcome = await _pass_with(tmp_path / "inst" / _stamp(5), lambda directory: calls.append(directory))  # type: ignore[attr-defined]
    assert outcome.status is BackupPassStatus.DONE  # type: ignore[attr-defined]
    assert calls == [tmp_path / "inst" / _stamp(5)]


async def test_a_failed_backup_does_not_purge(tmp_path: Path) -> None:
    calls: list[Path] = []
    outcome = await _pass_with(  # type: ignore[attr-defined]
        tmp_path, lambda directory: calls.append(directory), backup_error=OSError("disco lleno")
    )
    assert outcome.status is BackupPassStatus.FAILED  # type: ignore[attr-defined]
    assert calls == []


async def test_a_purge_failure_does_not_turn_a_good_backup_into_a_failed_one(tmp_path: Path) -> None:
    boom = OSError("volumen de solo lectura")

    def failing_purge(_directory: Path) -> None:
        raise boom

    outcome = await _pass_with(tmp_path, failing_purge)  # type: ignore[attr-defined]
    assert outcome.status is BackupPassStatus.DONE  # type: ignore[attr-defined]
    assert outcome.error is None  # type: ignore[attr-defined]
    assert outcome.retention_error is boom  # type: ignore[attr-defined]


def test_shutil_is_the_default_remover() -> None:
    import inspect

    assert inspect.signature(purge_old_backups).parameters["remove_tree"].default is shutil.rmtree
