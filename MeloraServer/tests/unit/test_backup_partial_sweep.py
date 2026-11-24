"""Barrido de `.partial`: solo borra restos propios, respeta la copia en curso y renombra antes de borrar."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from melora.backup.partial_sweep import sweep_partial_backups

DEAD = "20260101T020000Z"
CURRENT = "20260102T020000Z"


def _make_partial(instance_dir: Path, name: str) -> Path:
    directory = instance_dir / name
    directory.mkdir()
    (directory / "melora.dump").write_bytes(b"x")
    return directory


def test_sweeps_dead_partial_and_leaves_good_copy(tmp_path: Path) -> None:
    dead = _make_partial(tmp_path, DEAD + ".partial")
    good = _make_partial(tmp_path, "20251231T020000Z")

    result = sweep_partial_backups(tmp_path)

    assert result.swept == (DEAD + ".partial",)
    assert not dead.exists()
    assert not (tmp_path / (DEAD + ".purging")).exists()
    assert good.exists()


@pytest.mark.parametrize("name", ["backup.partial", "foo.partial", "20260101.partial", "20260101T020000Z.partial.partial"])
def test_name_that_does_not_fit_is_never_touched(tmp_path: Path, name: str) -> None:
    stranger = _make_partial(tmp_path, name)

    result = sweep_partial_backups(tmp_path)

    assert stranger.exists()
    assert result.swept == ()
    assert result.skipped == (name,)


def test_excluded_in_progress_partial_is_kept(tmp_path: Path) -> None:
    current = _make_partial(tmp_path, CURRENT + ".partial")
    dead = _make_partial(tmp_path, DEAD + ".partial")

    result = sweep_partial_backups(tmp_path, exclude=current)

    assert current.exists()
    assert not dead.exists()
    assert result.swept == (DEAD + ".partial",)
    assert result.skipped == (CURRENT + ".partial",)


def test_exclude_without_suffix_also_protects(tmp_path: Path) -> None:
    current = _make_partial(tmp_path, CURRENT + ".partial")

    sweep_partial_backups(tmp_path, exclude=tmp_path / CURRENT)

    assert current.exists()


def test_regular_file_with_partial_name_is_not_touched(tmp_path: Path) -> None:
    file_path = tmp_path / (DEAD + ".partial")
    file_path.write_bytes(b"x")

    result = sweep_partial_backups(tmp_path)

    assert file_path.exists()
    assert result.skipped == (DEAD + ".partial",)


def test_symlink_is_skipped_and_target_survives(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_bytes(b"x")
    instance_dir = tmp_path / "instance"
    instance_dir.mkdir()
    link = instance_dir / (DEAD + ".partial")
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("no se pueden crear enlaces simbolicos aqui")

    result = sweep_partial_backups(instance_dir)

    assert link.is_symlink()
    assert (target / "keep.txt").exists()
    assert result.skipped == (DEAD + ".partial",)


def test_does_not_go_up_a_level(tmp_path: Path) -> None:
    sibling = _make_partial(tmp_path, DEAD + ".partial")
    instance_dir = tmp_path / "instance"
    instance_dir.mkdir()

    sweep_partial_backups(instance_dir)

    assert sibling.exists()


def test_renames_before_removing(tmp_path: Path) -> None:
    _make_partial(tmp_path, DEAD + ".partial")
    seen: list[str] = []

    def spy(path: Path) -> None:
        seen.append(path.name)
        assert not (tmp_path / (DEAD + ".partial")).exists()
        assert path.exists()

    result = sweep_partial_backups(tmp_path, remove_tree=spy)

    assert seen == [DEAD + ".purging"]
    assert result.swept == (DEAD + ".partial",)


def test_removal_failure_is_accumulated_and_does_not_stop_the_sweep(tmp_path: Path) -> None:
    other = "20260103T020000Z"
    _make_partial(tmp_path, DEAD + ".partial")
    _make_partial(tmp_path, other + ".partial")

    def flaky(path: Path) -> None:
        if path.name.startswith(DEAD):
            raise PermissionError("denied")
        for child in path.iterdir():
            os.remove(child)
        path.rmdir()

    result = sweep_partial_backups(tmp_path, remove_tree=flaky)

    assert result.failed == (DEAD + ".partial",)
    assert result.swept == (other + ".partial",)
    # Lo que fallo queda como `.purging`, que `purge_old_backups` termina; nunca vuelve a ser `.partial`.
    assert (tmp_path / (DEAD + ".purging")).exists()
    assert not (tmp_path / (DEAD + ".partial")).exists()


def test_unreadable_entry_is_skipped_and_the_rest_is_still_swept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulado: en el Python 3.12 de produccion `is_symlink` relanza EACCES; en este Windows/3.14 no se puede
    # reproducir el error real, asi que se parchea el predicado para que lance solo con la entrada ilegible.
    unreadable_name = "20260103T020000Z.partial"
    _make_partial(tmp_path, "20260101T020000Z.partial")
    unreadable = _make_partial(tmp_path, unreadable_name)
    _make_partial(tmp_path, "20260105T020000Z.partial")
    real_is_symlink = Path.is_symlink

    def flaky_is_symlink(self: Path) -> bool:
        if self.name == unreadable_name:
            raise PermissionError(13, "denied")
        return real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", flaky_is_symlink)

    result = sweep_partial_backups(tmp_path)

    assert result.skipped == (unreadable_name,)
    assert result.swept == ("20260101T020000Z.partial", "20260105T020000Z.partial")
    assert result.failed == ()
    assert unreadable.exists()


def test_listing_failure_does_not_propagate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Simulado por el mismo motivo: `iterdir` lanza EACCES si el directorio no se puede leer.
    def denied(self: Path) -> object:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(Path, "iterdir", denied)

    result = sweep_partial_backups(tmp_path)

    assert result.listing_failed is True
    assert result.swept == () and result.skipped == () and result.failed == ()


def test_existing_empty_purging_is_not_replaced(tmp_path: Path) -> None:
    partial = _make_partial(tmp_path, DEAD + ".partial")
    purging = tmp_path / (DEAD + ".purging")
    purging.mkdir()  # vacio: en POSIX `rename` lo reemplazaria sin avisar
    removed: list[Path] = []

    result = sweep_partial_backups(tmp_path, remove_tree=removed.append)

    assert result.failed == (DEAD + ".partial",)
    assert result.swept == ()
    assert removed == []
    assert partial.exists()
    assert purging.exists()


def test_undeterminable_purging_goes_to_failed_with_a_trace_and_nothing_is_renamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # El EACCES real no se reproduce en este Windows: se simula haciendo que `lstat` falle solo para el `.purging`.
    # En Linux (produccion) `os.path.lexists` pasaria por ese `lstat` y daria False: se renombraria y se borraria.
    partial = _make_partial(tmp_path, DEAD + ".partial")
    real_lstat = os.lstat

    def lstat_refusing_purging(path: object, *args: object, **kwargs: object) -> object:
        if str(path).endswith(".purging"):
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", lstat_refusing_purging)
    removed: list[Path] = []

    with caplog.at_level("ERROR"):
        result = sweep_partial_backups(tmp_path, remove_tree=removed.append)

    assert result.failed == (DEAD + ".partial",)
    assert result.swept == ()
    assert removed == []
    assert partial.exists()
    assert "no se pudo comprobar si existe" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_purging_that_became_a_symlink_is_reported_and_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _make_partial(tmp_path, DEAD + ".partial")
    removed: list[Path] = []
    monkeypatch.setattr(os.path, "islink", lambda path: str(path).endswith(".purging"))

    with caplog.at_level("ERROR"):
        result = sweep_partial_backups(tmp_path, remove_tree=removed.append)

    assert result.failed == (DEAD + ".partial",)
    assert removed == []
    assert "enlace simbolico" in caplog.text


def test_unvalidated_name_is_logged_escaped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    hostile = "x\nFAKE LINE.partial"
    try:
        _make_partial(tmp_path, hostile)
    except OSError:
        pytest.skip("este sistema de ficheros no admite saltos de linea en nombres")

    with caplog.at_level("WARNING"):
        sweep_partial_backups(tmp_path)

    assert "\nFAKE LINE" not in caplog.text
    assert "\\n" in caplog.text


def test_logs_do_not_contain_absolute_paths(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    _make_partial(tmp_path, "foo.partial")

    with caplog.at_level("DEBUG"):
        sweep_partial_backups(tmp_path)

    assert caplog.records
    assert str(tmp_path) not in caplog.text
