"""Operaciones con efectos del actualizador de yt-dlp (ADR-0010 §4.2 punto 3
a, b, c; D-160): consultar PyPI, instalar en un entorno nuevo y probarlo.

Red y subprocesos son inyectables (`fetch`, `run`) para que las pruebas no
toquen ni PyPI ni pip. No conmuta `current` ni escribe `.ready`: eso es
`ytdlp_toolchain.switch_to`. Tampoco planifica ni audita.

Regla de salida: la URL firmada que imprime la prueba de humo lleva la IP del
worker y caduca; **nunca** aparece en un log, en una excepción ni en la causa
de un resultado. Las causas de este módulo son textos fijos.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from melora.acquisition.ytdlp_toolchain import (
    canonical_version,
    current_version,
    parse_version,
    version_dir,
)
from melora.platform.subprocess_env import minimal_subprocess_env
from melora.providers.youtube_music_audio import _HARDENING_FLAGS, _js_runtime_flags

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
SMOKE_VIDEO_ENV = "MELORA_YTDLP_SMOKE_VIDEO_ID"
DEFAULT_SMOKE_VIDEO_ID = "rxCtD4Dc-yY"

PYPI_TIMEOUT_SECONDS = 20.0
VENV_TIMEOUT_SECONDS = 120.0
PIP_TIMEOUT_SECONDS = 300.0
SMOKE_TIMEOUT_SECONDS = 90.0

_MAX_PYPI_BYTES = 20 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024


class _Readable(Protocol):
    def read1(self, size: int, /) -> bytes: ...


_VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
_EJS_VERSION_PATTERN = re.compile(r"^\d{1,4}(\.\d{1,4}){1,3}$", re.ASCII)
_EJS_REQUIREMENT_PATTERN = re.compile(
    r"^\s*yt-dlp-ejs\s*==\s*([^\s;]+)\s*(?:;(.*))?$", re.IGNORECASE
)
#: Textos reales de yt-dlp (verificados en la 2026.8.19 de la imagen).
_SMOKE_STDERR_MARKERS = (
    "no supported javascript runtime",
    "n challenge solving failed",
    "signature solving failed",
)


class InstallOutcome(Enum):
    OK = "ok"
    PYPI_UNREACHABLE = "pypi_unreachable"
    INSTALL_FAILED = "install_failed"
    SMOKE_FAILED = "smoke_failed"


@dataclass(frozen=True)
class PypiRelease:
    version: str  # canónica
    ejs_version: str | None  # None: instalar la última de yt-dlp-ejs


@dataclass(frozen=True)
class StepResult:
    outcome: InstallOutcome
    cause: str  # corta, fija, sin URL


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class PypiUnreachable(Exception):
    """Mensaje fijo; no lleva texto de la excepción original."""


Fetch = Callable[[str, float], bytes]
Run = Callable[[list[str], float], CommandResult]


def default_fetch(url: str, timeout: float) -> bytes:
    """`urlopen` con la validación TLS por defecto, tope de tamaño y plazo total."""

    def fetch_body() -> bytes:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            return read_within_deadline(response, timeout)

    return run_within_deadline(fetch_body, timeout)


def run_within_deadline(work: Callable[[], bytes], deadline_seconds: float) -> bytes:
    """Plazo total real, también para conexión y cabeceras, que `read1` no cubre:
    el `timeout` de socket es por `recv`, así que un servidor que goteé un byte
    cada 19 s las alargaría días. Sin dependencias nuevas: la consulta corre en un
    hilo demonio y se abandona su espera al vencer; el hilo termina solo, porque
    el cuerpo vuelve a comprobar el plazo en cada `recv` y cada `recv` tiene su
    propio timeout. Lanza `TimeoutError` (un `OSError`: `PYPI_UNREACHABLE`)."""
    outcome: dict[str, object] = {}

    def target() -> None:
        try:
            outcome["body"] = work()
        except BaseException as exc:  # noqa: BLE001 - se re-lanza en el hilo llamante
            outcome["error"] = exc

    worker = threading.Thread(target=target, name="pypi-fetch", daemon=True)
    worker.start()
    worker.join(deadline_seconds)
    if worker.is_alive():
        raise TimeoutError("pypi query exceeded total deadline")
    if "error" in outcome:
        raise outcome["error"]  # type: ignore[misc]
    return outcome["body"]  # type: ignore[return-value]


def read_within_deadline(
    response: _Readable,
    deadline_seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> bytes:
    """El `timeout` de `urlopen` es por operación de socket: un servidor que goteé
    bytes alargaría la lectura sin límite. Aquí el plazo cuenta el total; al
    pasarlo se lanza `TimeoutError` (un `OSError`, o sea `PYPI_UNREACHABLE`).
    Se usa `read1`, que hace como mucho un `recv`: `read(n)` encadena `recv`
    hasta reunir `n` bytes y no devolvería el control para comprobar el plazo."""
    deadline = clock() + deadline_seconds
    chunks: list[bytes] = []
    remaining = _MAX_PYPI_BYTES
    while remaining > 0:
        chunk = response.read1(min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
        if clock() > deadline:
            raise TimeoutError("pypi read exceeded total deadline")
    return b"".join(chunks)


def default_run(argv: list[str], timeout: float) -> CommandResult:
    completed = subprocess.run(  # noqa: S603
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=minimal_subprocess_env(),
        stdin=subprocess.DEVNULL,
        check=False,
    )
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


def query_latest_release(
    fetch: Fetch = default_fetch, timeout: float = PYPI_TIMEOUT_SECONDS
) -> PypiRelease:
    try:
        payload = json.loads(fetch(PYPI_URL, timeout))
        info = payload["info"]
        raw_version = info["version"]
    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
        raise PypiUnreachable(f"pypi query failed ({type(exc).__name__})") from None
    if not isinstance(raw_version, str) or parse_version(raw_version) is None:
        raise PypiUnreachable("pypi returned an invalid yt-dlp version")
    return PypiRelease(
        version=canonical_version(raw_version),
        ejs_version=_ejs_pin(info.get("requires_dist")),
    )


def _ejs_pin(requires_dist: object) -> str | None:
    """`yt-dlp-ejs==X; extra == "default"` -> `X`. Una versión con forma
    inesperada se trata como ausente: nunca llega a un argumento sin validar."""
    if not isinstance(requires_dist, list):
        return None
    for requirement in requires_dist:
        if not isinstance(requirement, str):
            continue
        match = _EJS_REQUIREMENT_PATTERN.match(requirement)
        if match and _EJS_VERSION_PATTERN.match(match.group(1)):
            return match.group(1)
    return None


def install_environment(
    root: Path,
    release: PypiRelease,
    run: Run = default_run,
    python_executable: str = sys.executable,
) -> StepResult:
    """Crea `version_dir(root, v)` con venv y `pip install`. Si falla, borra el
    directorio. No escribe `.ready`."""
    target = version_dir(root, release.version)
    pip_targets = [f"yt-dlp=={release.version}"]
    pip_targets.append(
        f"yt-dlp-ejs=={release.ejs_version}" if release.ejs_version else "yt-dlp-ejs"
    )
    _clear_stale_directory(root, target)
    try:
        venv = run([python_executable, "-m", "venv", str(target)], VENV_TIMEOUT_SECONDS)
        if venv.returncode != 0:
            return _install_failed(target, "venv creation failed")
        pip = run(
            [
                str(target / "bin" / "pip"), "install",
                "--no-deps", "--only-binary", ":all:", "--no-cache-dir",
                *pip_targets,
            ],
            PIP_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _install_failed(target, "install command could not complete")
    if pip.returncode != 0:
        return _install_failed(target, "pip install failed")
    return StepResult(InstallOutcome.OK, "installed")


def _clear_stale_directory(root: Path, target: Path) -> None:
    """Un directorio ya existente de esa versión (p. ej. el «anterior» conservado
    tras retirar `current` por yank) traería un `.ready` viejo bajo el venv
    nuevo. Se borra salvo que sea el destino de `current`. Un enlace se quita,
    nunca se sigue."""
    if target.is_symlink():
        target.unlink()
        return
    if not target.exists() or current_version(root) == target.name:
        return
    shutil.rmtree(target)


def _install_failed(target: Path, cause: str) -> StepResult:
    shutil.rmtree(target, ignore_errors=True)
    return StepResult(InstallOutcome.INSTALL_FAILED, cause)


def smoke_video_id(environ: dict[str, str] | None = None) -> str:
    source = os.environ if environ is None else environ
    # Vacío o en blanco = sin configurar: compose pasa `${VAR:-}` como cadena vacía.
    value = source.get(SMOKE_VIDEO_ENV, "").strip() or DEFAULT_SMOKE_VIDEO_ID
    if _VIDEO_ID_PATTERN.match(value) is None:
        raise ValueError(f"{SMOKE_VIDEO_ENV} is not a valid video id")
    return value


def smoke_test(
    root: Path,
    version: str,
    video_id: str,
    run: Run = default_run,
) -> StepResult:
    """Prueba de humo del entorno instalado. No borra nada: decidir qué hacer
    con un entorno que falla es de quien llama."""
    if _VIDEO_ID_PATTERN.match(video_id) is None:
        raise ValueError("invalid smoke video id")
    binary = str(version_dir(root, version) / "bin" / "yt-dlp")
    try:
        reported = run([binary, "--version"], SMOKE_TIMEOUT_SECONDS)
        if reported.returncode != 0 or not _same_version(reported.stdout, version):
            return StepResult(InstallOutcome.SMOKE_FAILED, "version mismatch")
        simulation = run(
            [
                binary, *_js_runtime_flags(), *_HARDENING_FLAGS,
                "--simulate", "--no-playlist", "-f", "bestaudio",
                "--print", "%(format_id)s|%(acodec)s|%(vcodec)s|%(url)s",
                "--", video_id,
            ],
            SMOKE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return StepResult(InstallOutcome.SMOKE_FAILED, "smoke command could not complete")
    return _judge_simulation(simulation)


def _same_version(output: str, expected: str) -> bool:
    reported = parse_version(output.strip())
    return reported is not None and reported == parse_version(expected)


def _judge_simulation(simulation: CommandResult) -> StepResult:
    stderr = simulation.stderr.lower()
    if any(marker in stderr for marker in _SMOKE_STDERR_MARKERS):
        return StepResult(InstallOutcome.SMOKE_FAILED, "javascript challenge not solved")
    if simulation.returncode != 0:
        return StepResult(InstallOutcome.SMOKE_FAILED, "yt-dlp exited with an error")
    lines = simulation.stdout.strip().splitlines()
    fields = lines[-1].split("|", 3) if lines else []
    if len(fields) != 4:
        return StepResult(InstallOutcome.SMOKE_FAILED, "unexpected simulation output")
    _format_id, audio_codec, video_codec, url = fields
    if video_codec != "none":
        return StepResult(InstallOutcome.SMOKE_FAILED, "selected format has video")
    if audio_codec in ("none", ""):
        return StepResult(InstallOutcome.SMOKE_FAILED, "selected format has no audio")
    if not url.startswith("https://"):
        return StepResult(InstallOutcome.SMOKE_FAILED, "selected format has no https url")
    return StepResult(InstallOutcome.OK, "smoke passed")


def fetch_release(
    fetch: Fetch = default_fetch,
) -> PypiRelease | StepResult:
    """Envoltorio que convierte `PypiUnreachable` en resultado explícito."""
    try:
        return query_latest_release(fetch)
    except PypiUnreachable as exc:
        return StepResult(InstallOutcome.PYPI_UNREACHABLE, str(exc))
