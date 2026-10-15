"""Actualizador de yt-dlp: decisión pura y ficheros (ADR-0010 §4.2 punto 3)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from melora.acquisition.ytdlp_toolchain import (
    ActionKind,
    UpdateAction,
    canonical_version,
    current_version,
    decide_actions,
    parse_version,
    remove_incomplete,
    retire_current,
    switch_to,
    valid_current_dir,
)


def _symlinks_available(tmp_path: Path) -> bool:
    probe = tmp_path / "probe_target"
    probe.mkdir()
    try:
        os.symlink("probe_target", tmp_path / "probe_link", target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    return True


@pytest.fixture
def root(tmp_path: Path) -> Path:
    toolchain = tmp_path / "ytdlp"
    toolchain.mkdir()
    if not _symlinks_available(tmp_path):
        pytest.skip("os.symlink no disponible en este entorno (privilegios de Windows)")
    return toolchain


def _install(root: Path, version: str, *, ready: bool = True) -> Path:
    env = root / version
    (env / "bin").mkdir(parents=True)
    (env / "bin" / "yt-dlp").touch()
    if ready:
        (env / ".ready").touch()
    return env


def _names(root: Path) -> set[str]:
    return {p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()}


# --- versiones y decisión (puras, sin symlinks) ---


def test_version_comparison_is_numeric_not_lexical() -> None:
    assert parse_version("2026.10.2") > parse_version("2026.9.30")
    assert parse_version("2026.8.19") == parse_version("2026.08.19")
    assert canonical_version("2026.08.09") == "2026.8.9"


@pytest.mark.parametrize("bad", ["", "latest", "2026.8", "../2026.8.19", "2026.8.19.1", "٢٠٢٦.٨.١٩"])
def test_parse_version_rejects_non_versions(bad: str) -> None:
    assert parse_version(bad) is None


def _kinds(*args: str | None) -> tuple[ActionKind, ...]:
    return tuple(action.kind for action in decide_actions(*args))  # type: ignore[arg-type]


def test_nothing_when_latest_is_not_newer_than_image() -> None:
    assert _kinds("2026.8.19", "2026.08.19", None) == (ActionKind.NOTHING,)
    assert _kinds("2026.8.1", "2026.8.19", None) == (ActionKind.NOTHING,)


def test_nothing_when_latest_is_not_newer_than_current() -> None:
    assert _kinds("2026.9.1", "2026.8.19", "2026.9.1") == (ActionKind.NOTHING,)


def test_install_when_latest_newer_than_image_without_current() -> None:
    assert decide_actions("2026.9.1", "2026.8.19", None) == (
        UpdateAction(ActionKind.INSTALL, "2026.9.1"),
    )


def test_install_compares_against_current_not_image() -> None:
    assert _kinds("2026.9.5", "2026.8.19", "2026.9.1") == (ActionKind.INSTALL,)
    assert _kinds("2026.9.5", "2026.8.19", "2026.9.5") == (ActionKind.NOTHING,)


def test_retire_when_image_is_newer_than_current() -> None:
    assert _kinds("2026.10.1", "2026.10.1", "2026.9.9") == (ActionKind.RETIRE_CURRENT,)


def test_retire_and_install_in_same_pass_when_image_newer_and_latest_newer_still() -> None:
    assert decide_actions("2026.10.2", "2026.10.1", "2026.9.9") == (
        UpdateAction(ActionKind.RETIRE_CURRENT),
        UpdateAction(ActionKind.INSTALL, "2026.10.2"),
    )


def test_retire_yanked_when_current_is_newer_than_latest() -> None:
    assert _kinds("2026.8.1", "2026.8.19", "2026.9.5") == (ActionKind.RETIRE_YANKED,)
    assert _kinds("2026.8.19", "2026.8.19", "2026.9.5") == (ActionKind.RETIRE_YANKED,)


def test_retire_yanked_and_install_when_current_above_latest_above_image() -> None:
    assert decide_actions("2026.9.1", "2026.8.19", "2026.9.5") == (
        UpdateAction(ActionKind.RETIRE_YANKED),
        UpdateAction(ActionKind.INSTALL, "2026.9.1"),
    )
    assert decide_actions("2026.9.1", "2026.8.19", "9999.1.1") == (
        UpdateAction(ActionKind.RETIRE_YANKED),
        UpdateAction(ActionKind.INSTALL, "2026.9.1"),
    )


def test_numeric_comparison_matters_for_decision() -> None:
    # Lexicográficamente "2026.9.30" > "2026.10.2": no debe instalar al revés.
    assert _kinds("2026.9.30", "2026.10.2", None) == (ActionKind.NOTHING,)


# --- ficheros ---


def test_remove_incomplete_deletes_only_dirs_without_ready(root: Path) -> None:
    _install(root, "2026.8.1")
    _install(root, "2026.9.1", ready=False)
    (root / "otra_cosa").mkdir()

    removed = remove_incomplete(root)

    assert removed == ["2026.9.1"]
    assert _names(root) == {"2026.8.1", "otra_cosa"}


def test_remove_incomplete_never_deletes_the_directory_current_points_to(root: Path) -> None:
    _install(root, "2026.9.1", ready=False)  # current apunta aquí pero sin .ready
    os.symlink("2026.9.1", root / "current", target_is_directory=True)
    _install(root, "2026.9.2", ready=False)

    removed = remove_incomplete(root)

    assert removed == ["2026.9.2"]
    assert (root / "2026.9.1").is_dir()


def test_switch_writes_ready_and_points_current(root: Path) -> None:
    env = _install(root, "2026.9.1", ready=False)

    previous = switch_to(root, "2026.9.1")

    assert previous is None
    assert (env / ".ready").is_file()
    assert current_version(root) == "2026.9.1"
    assert (root / "current" / "bin").is_dir()


def test_switch_missing_environment_leaves_current_untouched(root: Path) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")

    with pytest.raises(FileNotFoundError):
        switch_to(root, "2026.9.1")

    assert current_version(root) == "2026.8.1"


def test_switch_replaces_existing_current_atomically_and_no_temp_left(root: Path) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")
    _install(root, "2026.9.1")

    previous = switch_to(root, "2026.9.1")

    assert previous == "2026.8.1"
    assert current_version(root) == "2026.9.1"
    assert not (root / "current.switching").exists()
    assert not (root / "current.switching").is_symlink()


def test_retention_keeps_active_and_previous_and_deletes_the_rest(root: Path) -> None:
    _install(root, "2026.7.1")
    switch_to(root, "2026.7.1")
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")
    _install(root, "2026.9.1")
    # Aquí 2026.7.1 es el anterior y se conserva.
    assert _names(root) == {"2026.7.1", "2026.8.1", "2026.9.1"}

    previous = switch_to(root, "2026.9.1")

    assert previous == "2026.8.1"
    # El anterior (8.1) se conserva aunque acabe de dejar de ser current;
    # 7.1 era antiguo y se borra.
    assert _names(root) == {"2026.8.1", "2026.9.1"}


def test_retention_never_deletes_the_one_that_just_became_previous(root: Path) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")
    _install(root, "2026.9.1")

    switch_to(root, "2026.9.1")

    assert (root / "2026.8.1" / ".ready").is_file()


def test_retention_does_not_delete_incomplete_dirs(root: Path) -> None:
    _install(root, "2026.8.1")
    _install(root, "2026.9.1", ready=False)

    switch_to(root, "2026.8.1")

    assert "2026.9.1" in _names(root)


def test_previous_is_taken_before_the_replace_even_if_current_was_retired(root: Path) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")
    _install(root, "2026.9.1")
    retire_current(root)

    previous = switch_to(root, "2026.9.1")

    # Sin current no hay anterior: 8.1 es un completo cualquiera y se borra.
    assert previous is None
    assert _names(root) == {"2026.9.1"}


def test_retire_removes_link_but_keeps_environments(root: Path) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")

    retire_current(root)

    assert current_version(root) is None
    assert not (root / "current").is_symlink()
    assert _names(root) == {"2026.8.1"}


def test_retire_without_current_is_a_noop(root: Path) -> None:
    retire_current(root)
    assert current_version(root) is None


def test_failed_retention_cleanup_does_not_undo_or_raise(
    root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _install(root, "2026.8.1")
    switch_to(root, "2026.8.1")
    _install(root, "2026.7.1")
    _install(root, "2026.9.1", ready=False)

    def failing_rmtree(_path: object) -> None:
        raise PermissionError("/secret/path")

    monkeypatch.setattr("melora.acquisition.ytdlp_toolchain.shutil.rmtree", failing_rmtree)
    with caplog.at_level("WARNING"):
        previous = switch_to(root, "2026.9.1")

    assert previous == "2026.8.1"
    assert current_version(root) == "2026.9.1"
    assert (root / "2026.9.1" / ".ready").is_file()
    assert "PermissionError" in caplog.text
    assert "/secret/path" not in caplog.text


def test_current_without_the_binary_is_not_valid(root: Path) -> None:
    env = _install(root, "2026.9.1")
    switch_to(root, "2026.9.1")
    assert current_version(root) == "2026.9.1"

    (env / "bin" / "yt-dlp").unlink()

    assert valid_current_dir(root) is None
    assert current_version(root) is None
