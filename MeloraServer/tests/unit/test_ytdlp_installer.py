"""Instalador y prueba de humo de yt-dlp con red y subprocesos falsos."""

from __future__ import annotations

import json
import subprocess
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from melora.acquisition.ytdlp_installer import (
    CommandResult,
    InstallOutcome,
    PypiRelease,
    PypiUnreachable,
    fetch_release,
    install_environment,
    query_latest_release,
    read_within_deadline,
    run_within_deadline,
    smoke_test,
    smoke_video_id,
)

SIGNED_URL = "https://rr1.googlevideo.com/videoplayback?ip=203.0.113.9&sig=SECRET"


def _pypi(version: str = "2026.8.19", requires: list[str] | None = None) -> bytes:
    info = {"version": version, "requires_dist": requires}
    return json.dumps({"info": info}).encode()


def _fetch_of(body: bytes):
    return lambda url, timeout: body


def test_query_reads_version_and_ejs_pin() -> None:
    body = _pypi(
        "2026.08.19",
        ['yt-dlp-ejs==0.8.0; extra == "default"', "brotli; extra == 'default'"],
    )
    release = query_latest_release(_fetch_of(body))
    assert release == PypiRelease("2026.8.19", "0.8.0")


def test_query_without_ejs_requirement_gives_none() -> None:
    assert query_latest_release(_fetch_of(_pypi(requires=["brotli"]))).ejs_version is None
    assert query_latest_release(_fetch_of(_pypi(requires=None))).ejs_version is None


def test_query_rejects_hostile_ejs_version() -> None:
    body = _pypi(requires=['yt-dlp-ejs==0.8.0 --index-url http://evil; extra == "default"'])
    assert query_latest_release(_fetch_of(body)).ejs_version is None


def test_query_rejects_invalid_version() -> None:
    with pytest.raises(PypiUnreachable):
        query_latest_release(_fetch_of(_pypi("../etc")))


def test_query_network_error_is_unreachable_without_original_text() -> None:
    def failing(url: str, timeout: float) -> bytes:
        raise urllib.error.URLError("secret-host-detail")

    with pytest.raises(PypiUnreachable) as caught:
        query_latest_release(failing)
    assert "secret-host-detail" not in str(caught.value)


def test_query_bad_json_is_unreachable() -> None:
    with pytest.raises(PypiUnreachable):
        query_latest_release(_fetch_of(b"<html>"))


def test_fetch_release_wraps_unreachable() -> None:
    result = fetch_release(_fetch_of(b"{}"))
    assert result.outcome is InstallOutcome.PYPI_UNREACHABLE


class _Recorder:
    def __init__(self, results: list[CommandResult | Exception]) -> None:
        self.results = list(results)
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], timeout: float) -> CommandResult:
        self.calls.append(argv)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


OK = CommandResult(0, "", "")


def test_install_runs_venv_then_pip_with_safe_flags(tmp_path: Path) -> None:
    run = _Recorder([OK, OK])
    result = install_environment(
        tmp_path, PypiRelease("2026.8.19", "0.8.0"), run, python_executable="py"
    )
    assert result.outcome is InstallOutcome.OK
    venv_call, pip_call = run.calls
    assert venv_call == ["py", "-m", "venv", str(tmp_path / "2026.8.19")]
    assert pip_call[1:] == [
        "install", "--no-deps", "--only-binary", ":all:", "--no-cache-dir",
        "yt-dlp==2026.8.19", "yt-dlp-ejs==0.8.0",
    ]
    assert not any("trusted-host" in a or "index" in a for a in pip_call)


def test_install_without_ejs_pin_installs_latest_ejs(tmp_path: Path) -> None:
    run = _Recorder([OK, OK])
    install_environment(tmp_path, PypiRelease("2026.8.19", None), run)
    assert run.calls[1][-1] == "yt-dlp-ejs"


@pytest.mark.parametrize(
    "results",
    [
        [CommandResult(1, "", "boom")],
        [OK, CommandResult(1, "", "no wheel")],
        [OK, subprocess.TimeoutExpired("pip", 1)],
        [OSError("no python")],
    ],
)
def test_install_failure_removes_directory(tmp_path: Path, results) -> None:
    target = tmp_path / "2026.8.19"

    class Creating(_Recorder):
        def __call__(self, argv, timeout):
            target.mkdir(exist_ok=True)
            (target / "partial").touch()
            return super().__call__(argv, timeout)

    result = install_environment(tmp_path, PypiRelease("2026.8.19", None), Creating(results))
    assert result.outcome is InstallOutcome.INSTALL_FAILED
    assert not target.exists()


def _good_simulation(video_codec: str = "none") -> CommandResult:
    return CommandResult(0, f"251|opus|{video_codec}|{SIGNED_URL}\n", "")


def test_smoke_passes_and_uses_hardened_flags(tmp_path: Path) -> None:
    run = _Recorder([CommandResult(0, "2026.08.19\n", ""), _good_simulation()])
    result = smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run)
    assert result.outcome is InstallOutcome.OK
    argv = run.calls[1]
    assert "--ignore-config" in argv and "--no-remote-components" in argv
    assert "--js-runtimes" in argv
    assert argv[-2:] == ["--", "rxCtD4Dc-yY"]


def test_smoke_fails_when_version_differs(tmp_path: Path) -> None:
    run = _Recorder([CommandResult(0, "2026.07.01\n", "")])
    result = smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run)
    assert result.outcome is InstallOutcome.SMOKE_FAILED
    assert result.cause == "version mismatch"


def test_smoke_fails_when_format_has_video(tmp_path: Path) -> None:
    run = _Recorder([CommandResult(0, "2026.8.19", ""), _good_simulation("avc1.640028")])
    result = smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run)
    assert result.outcome is InstallOutcome.SMOKE_FAILED
    assert result.cause == "selected format has video"


@pytest.mark.parametrize(
    "stderr",
    [
        "WARNING: No supported JavaScript runtime could be found.",
        "WARNING: [youtube] n challenge solving failed: Some formats may be missing",
        "WARNING: [youtube] Signature solving failed: Some formats may be missing",
    ],
)
def test_smoke_fails_on_challenge_warnings_even_with_exit_zero(tmp_path: Path, stderr: str) -> None:
    sim = CommandResult(0, f"251|opus|none|{SIGNED_URL}\n", stderr)
    run = _Recorder([CommandResult(0, "2026.8.19", ""), sim])
    result = smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run)
    assert result.outcome is InstallOutcome.SMOKE_FAILED


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "garbage",
        "251|none|none|https://x/y",
        "251|opus|none|http://x/y",
    ],
)
def test_smoke_fails_on_bad_output(tmp_path: Path, stdout: str) -> None:
    run = _Recorder([CommandResult(0, "2026.8.19", ""), CommandResult(0, stdout, "")])
    assert smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run).outcome is InstallOutcome.SMOKE_FAILED


def test_smoke_nonzero_exit_and_timeout_fail(tmp_path: Path) -> None:
    run = _Recorder([CommandResult(0, "2026.8.19", ""), CommandResult(1, "", "ERROR")])
    assert smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run).outcome is InstallOutcome.SMOKE_FAILED
    run = _Recorder([subprocess.TimeoutExpired("yt-dlp", 1)])
    assert smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run).outcome is InstallOutcome.SMOKE_FAILED


def test_signed_url_never_appears_in_any_result_cause(tmp_path: Path) -> None:
    cases = [
        _good_simulation("avc1"),
        CommandResult(1, f"251|opus|none|{SIGNED_URL}", f"ERROR {SIGNED_URL}"),
        CommandResult(0, f"251|opus|none|{SIGNED_URL}", "n challenge solving failed"),
        CommandResult(0, f"251|none|none|{SIGNED_URL}", ""),
        CommandResult(0, f"251|opus|none|{SIGNED_URL.replace('https', 'http')}", ""),
    ]
    for simulation in cases:
        run = _Recorder([CommandResult(0, "2026.8.19", ""), simulation])
        result = smoke_test(tmp_path, "2026.8.19", "rxCtD4Dc-yY", run)
        assert result.outcome is InstallOutcome.SMOKE_FAILED
        assert "googlevideo" not in result.cause and "203.0.113.9" not in result.cause


def test_smoke_video_id_default_override_and_validation() -> None:
    assert smoke_video_id({}) == "rxCtD4Dc-yY"
    assert smoke_video_id({"MELORA_YTDLP_SMOKE_VIDEO_ID": "abcdefghij_"}) == "abcdefghij_"
    with pytest.raises(ValueError):
        smoke_video_id({"MELORA_YTDLP_SMOKE_VIDEO_ID": "--exec=rm -rf"})
    with pytest.raises(ValueError):
        smoke_test(Path("."), "2026.8.19", "-oBAD", _Recorder([]))


def test_query_rejects_non_ascii_digits_in_ejs_version() -> None:
    body = _pypi(requires=['yt-dlp-ejs==٠.٣.٠; extra == "default"'])
    assert query_latest_release(_fetch_of(body)).ejs_version is None


class _DrippingResponse:
    """Un servidor lento: cada lectura devuelve pocos bytes y avanza el reloj."""

    def __init__(self, clock: list[float], seconds_per_read: float) -> None:
        self._clock = clock
        self._seconds_per_read = seconds_per_read
        self.reads = 0

    def read1(self, size: int, /) -> bytes:
        self.reads += 1
        self._clock[0] += self._seconds_per_read
        return b"x"


def test_slow_pypi_read_hits_the_total_deadline_and_is_unreachable() -> None:
    clock = [0.0]
    response = _DrippingResponse(clock, seconds_per_read=5.0)

    def fetch(_url: str, timeout: float) -> bytes:
        return read_within_deadline(response, timeout, clock=lambda: clock[0])

    result = fetch_release(fetch)
    assert result.outcome is InstallOutcome.PYPI_UNREACHABLE
    assert response.reads < 10  # cortó al pasar el plazo, no leyó hasta el tope


def test_fast_read_within_deadline_returns_everything() -> None:
    class Finite:
        def __init__(self) -> None:
            self.parts = [b"ab", b"cd", b""]

        def read1(self, size: int, /) -> bytes:
            return self.parts.pop(0)

    assert read_within_deadline(Finite(), 20.0, clock=lambda: 0.0) == b"abcd"


def test_read_uses_a_single_recv_per_call_not_read() -> None:
    """`read(n)` encadena `recv` hasta reunir n bytes; solo `read1` devuelve el
    control tras uno. Un falso sin `read` lo comprueba."""

    class OnlyRead1:
        def __init__(self) -> None:
            self.parts = [b"ab", b""]

        def read1(self, size: int, /) -> bytes:
            return self.parts.pop(0)

    assert read_within_deadline(OnlyRead1(), 20.0, clock=lambda: 0.0) == b"ab"  # type: ignore[arg-type]


def test_whole_query_is_abandoned_at_the_deadline_even_if_it_never_returns() -> None:
    release = threading.Event()

    def stuck_in_headers() -> bytes:
        release.wait(5)  # un byte cada 19 s en las cabeceras: no vuelve nunca
        return b"{}"

    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            run_within_deadline(stuck_in_headers, 0.1)
        assert time.monotonic() - started < 2
    finally:
        release.set()


def test_run_within_deadline_returns_the_body_and_reraises_errors() -> None:
    assert run_within_deadline(lambda: b"ok", 5.0) == b"ok"

    def failing() -> bytes:
        raise urllib.error.URLError("boom")

    with pytest.raises(urllib.error.URLError):
        run_within_deadline(failing, 5.0)


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_smoke_video_id_blank_uses_default(blank: str) -> None:
    assert smoke_video_id({"MELORA_YTDLP_SMOKE_VIDEO_ID": blank}) == "rxCtD4Dc-yY"


def test_install_clears_a_stale_directory_of_the_same_version(tmp_path: Path) -> None:
    stale = tmp_path / "2026.8.19"
    stale.mkdir()
    (stale / ".ready").touch()
    seen: list[bool] = []

    def run(argv: list[str], timeout: float) -> CommandResult:
        seen.append(stale.exists())
        return OK

    result = install_environment(
        tmp_path, PypiRelease("2026.8.19", "0.8.0"), run, python_executable="py"
    )

    assert result.outcome is InstallOutcome.OK
    assert seen[0] is False


def test_install_keeps_the_directory_that_current_points_to(tmp_path: Path) -> None:
    import os

    active = tmp_path / "2026.8.19"
    (active / "bin").mkdir(parents=True)
    (active / "bin" / "yt-dlp").touch()
    (active / ".ready").touch()
    os.symlink("2026.8.19", tmp_path / "current", target_is_directory=True)

    install_environment(
        tmp_path, PypiRelease("2026.8.19", "0.8.0"), _Recorder([OK, OK]), python_executable="py"
    )

    assert (active / ".ready").is_file()
