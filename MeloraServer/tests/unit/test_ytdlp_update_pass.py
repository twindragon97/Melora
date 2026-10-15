"""La pasada del actualizador de yt-dlp, con fakes de PyPI, subprocesos y auditoría."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

import pytest

from melora.acquisition.ytdlp_installer import CommandResult
from melora.acquisition.ytdlp_toolchain import current_version
from melora.acquisition.ytdlp_update_pass import run_update_pass
from melora.audit.entry import AuditEntry, AuditOutcome, ToolchainUpdateResult

IMAGE = "2026.8.19"
NEWER = "2026.9.1"
GOOD_SIMULATION = "140|mp4a.40.2|none|https://example.test/a"


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.entries: list[AuditEntry] = []
        self.fail = fail

    async def __call__(self, entry: AuditEntry) -> None:
        if self.fail:
            raise RuntimeError("db down")
        self.entries.append(entry)


class Pypi:
    def __init__(self, version: str | None = NEWER) -> None:
        self.version = version
        self.calls = 0

    def __call__(self, url: str, timeout: float) -> bytes:
        self.calls += 1
        if self.version is None:
            raise OSError("down")
        return json.dumps({"info": {"version": self.version, "requires_dist": None}}).encode()


class FakeRun:
    """Simula venv, pip y yt-dlp. `smoke` decide la salida de la simulación."""

    def __init__(self, *, pip_ok: bool = True, smoke_stdout: str = GOOD_SIMULATION) -> None:
        self.pip_ok = pip_ok
        self.smoke_stdout = smoke_stdout

    def __call__(self, argv: list[str], timeout: float) -> CommandResult:
        if "venv" in argv:
            (Path(argv[-1]) / "bin").mkdir(parents=True)
            (Path(argv[-1]) / "bin" / "yt-dlp").touch()
            return CommandResult(0, "", "")
        if "install" in argv:
            return CommandResult(0 if self.pip_ok else 1, "", "")
        if argv[1:] == ["--version"]:
            return CommandResult(0, NEWER, "")
        return CommandResult(0, self.smoke_stdout, "")


def _make_current(root: Path, version: str) -> None:
    (root / version / "bin").mkdir(parents=True)
    (root / version / "bin" / "yt-dlp").touch()
    (root / version / ".ready").touch()
    os.symlink(version, root / "current", target_is_directory=True)


def _pass(root: Path, recorder: Recorder, **overrides: object) -> ToolchainUpdateResult | None:
    kwargs: dict[str, object] = {
        "root": root,
        "record_audit": recorder,
        "fetch": Pypi(),
        "run": FakeRun(),
        "image_version_reader": lambda: IMAGE,
        "is_enabled": lambda: True,
    }
    kwargs.update(overrides)
    return asyncio.run(run_update_pass(**kwargs))  # type: ignore[arg-type]


def _summary(entry: AuditEntry) -> dict[str, object]:
    return entry.change_summary.as_json()


def test_install_switches_and_audits(tmp_path: Path) -> None:
    recorder = Recorder()
    result = _pass(tmp_path, recorder)
    assert result is ToolchainUpdateResult.SWITCHED
    assert current_version(tmp_path) == NEWER
    (entry,) = recorder.entries
    assert entry.outcome is AuditOutcome.SUCCEEDED
    assert entry.actor.kind.value == "system"
    assert _summary(entry) == {"from_version": IMAGE, "to_version": NEWER, "result": "switched"}


def test_smoke_failure_keeps_current_deletes_new_and_audits(tmp_path: Path) -> None:
    _make_current(tmp_path, IMAGE)
    recorder = Recorder()
    result = _pass(tmp_path, recorder, run=FakeRun(smoke_stdout="garbage"))
    assert result is ToolchainUpdateResult.SMOKE_FAILED
    assert current_version(tmp_path) == IMAGE
    assert not (tmp_path / NEWER).exists()
    (entry,) = recorder.entries
    assert entry.outcome is AuditOutcome.FAILED
    assert _summary(entry)["result"] == "smoke_failed"


def test_install_failure_keeps_current_and_audits(tmp_path: Path) -> None:
    recorder = Recorder()
    result = _pass(tmp_path, recorder, run=FakeRun(pip_ok=False))
    assert result is ToolchainUpdateResult.INSTALL_FAILED
    assert current_version(tmp_path) is None
    assert not (tmp_path / NEWER).exists()
    assert _summary(recorder.entries[0])["result"] == "install_failed"


def test_switch_failure_deletes_new_keeps_current_and_audits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_current(tmp_path, IMAGE)

    def failing_switch(_root: Path, _version: str) -> None:
        raise OSError("disk full /secret/path")

    monkeypatch.setattr("melora.acquisition.ytdlp_update_pass.switch_to", failing_switch)
    recorder = Recorder()
    result = _pass(tmp_path, recorder)
    assert result is ToolchainUpdateResult.INSTALL_FAILED
    assert current_version(tmp_path) == IMAGE
    assert not (tmp_path / NEWER).exists()
    (entry,) = recorder.entries
    assert entry.outcome is AuditOutcome.FAILED
    assert _summary(entry)["result"] == "install_failed"
    assert "secret" not in str(entry.reason)


def test_pypi_unreachable_audits_without_candidate(tmp_path: Path) -> None:
    recorder = Recorder()
    result = _pass(tmp_path, recorder, fetch=Pypi(version=None))
    assert result is ToolchainUpdateResult.PYPI_UNREACHABLE
    assert _summary(recorder.entries[0]) == {
        "from_version": IMAGE, "result": "pypi_unreachable",
    }
    assert "http" not in (recorder.entries[0].reason or "")


def test_nothing_new_does_not_audit_but_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    recorder = Recorder()
    with caplog.at_level(logging.INFO):
        result = _pass(tmp_path, recorder, fetch=Pypi(version=IMAGE))
    assert result is None
    assert recorder.entries == []
    assert "result=nothing" in caplog.text


def test_retires_current_older_than_image_and_audits(tmp_path: Path) -> None:
    _make_current(tmp_path, "2026.7.1")
    recorder = Recorder()
    result = _pass(tmp_path, recorder, fetch=Pypi(version=IMAGE))
    assert result is ToolchainUpdateResult.RETIRED
    assert current_version(tmp_path) is None
    assert (tmp_path / "2026.7.1").is_dir()
    assert _summary(recorder.entries[0]) == {
        "from_version": "2026.7.1", "to_version": IMAGE, "result": "retired",
    }


def test_yanked_current_is_retired_and_not_reinstalled_when_latest_is_image(
    tmp_path: Path,
) -> None:
    _make_current(tmp_path, "2026.9.5")
    recorder = Recorder()
    result = _pass(tmp_path, recorder, fetch=Pypi(version=IMAGE))
    assert result is ToolchainUpdateResult.RETIRED_YANKED
    assert current_version(tmp_path) is None
    (entry,) = recorder.entries
    assert entry.outcome is AuditOutcome.SUCCEEDED
    assert _summary(entry)["result"] == "retired_yanked"
    assert _summary(entry)["from_version"] == "2026.9.5"


def test_yanked_current_above_latest_above_image_retires_then_installs(
    tmp_path: Path,
) -> None:
    _make_current(tmp_path, "2026.9.5")
    recorder = Recorder()
    result = _pass(tmp_path, recorder, fetch=Pypi(version=NEWER))
    assert result is ToolchainUpdateResult.SWITCHED
    assert current_version(tmp_path) == NEWER
    assert [_summary(e)["result"] for e in recorder.entries] == ["retired_yanked", "switched"]


def test_image_newer_than_current_retires_then_installs_newer_latest(tmp_path: Path) -> None:
    _make_current(tmp_path, "2026.7.1")
    recorder = Recorder()
    result = _pass(tmp_path, recorder, fetch=Pypi(version=NEWER))
    assert result is ToolchainUpdateResult.SWITCHED
    assert current_version(tmp_path) == NEWER
    assert [_summary(e)["result"] for e in recorder.entries] == ["retired", "switched"]


def test_disabled_switch_does_nothing_and_skips_pypi(tmp_path: Path) -> None:
    recorder = Recorder()
    pypi = Pypi()
    result = _pass(tmp_path, recorder, fetch=pypi, is_enabled=lambda: False)
    assert result is None
    assert pypi.calls == 0
    assert recorder.entries == []


def test_removes_incomplete_environments_first(tmp_path: Path) -> None:
    (tmp_path / "2026.1.1").mkdir()
    _pass(tmp_path, Recorder(), fetch=Pypi(version=IMAGE))
    assert not (tmp_path / "2026.1.1").exists()


def test_unexpected_exception_is_swallowed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> str:
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR):
        assert _pass(tmp_path, Recorder(), image_version_reader=broken) is None
    assert "unexpected RuntimeError" in caplog.text


def test_audit_failure_does_not_undo_the_switch(tmp_path: Path) -> None:
    result = _pass(tmp_path, Recorder(fail=True))
    assert result is ToolchainUpdateResult.SWITCHED
    assert current_version(tmp_path) == NEWER


def test_failed_cleanup_after_the_switch_still_reports_switched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_current(tmp_path, IMAGE)
    (tmp_path / "2026.1.1").mkdir()
    (tmp_path / "2026.1.1" / ".ready").touch()

    def failing_rmtree(_path: object) -> None:
        raise PermissionError("busy")

    monkeypatch.setattr("melora.acquisition.ytdlp_toolchain.shutil.rmtree", failing_rmtree)
    recorder = Recorder()
    result = _pass(tmp_path, recorder)

    assert result is ToolchainUpdateResult.SWITCHED
    assert current_version(tmp_path) == NEWER
    assert (tmp_path / NEWER / ".ready").is_file()
    assert recorder.entries[0].outcome is AuditOutcome.SUCCEEDED
