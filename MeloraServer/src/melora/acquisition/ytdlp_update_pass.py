"""Una pasada del actualizador de yt-dlp (ADR-0010 §4.2 punto 3 d-g, D-160).

Encadena las piezas ya hechas: limpiar instalaciones a medias, consultar PyPI,
decidir, instalar, probar y conmutar. No programa nada (quién la llama y cada
cuánto es otra pieza) y **nunca lanza**: un worker no puede morir por esto.

Regla de seguridad (D-160): ante cualquier fallo `current` no se toca y sigue la
versión activa. El entorno nuevo que no pasa la prueba de humo se borra.

Auditoría solo cuando se instala o se retira algo, o cuando falla: «sin
novedades» va únicamente al registro. Los pasos bloqueantes (subprocesos, red,
disco) corren en un hilo para no parar el bucle de eventos del worker.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

from melora.acquisition.ytdlp_installer import (
    Fetch,
    InstallOutcome,
    PypiRelease,
    Run,
    StepResult,
    default_fetch,
    default_run,
    fetch_release,
    install_environment,
    smoke_test,
    smoke_video_id,
)
from melora.acquisition.ytdlp_toolchain import (
    IMAGE_BINARY_PATH,
    TOOLCHAIN_ROOT,
    ActionKind,
    canonical_version,
    current_version,
    decide_actions,
    remove_incomplete,
    retire_current,
    switch_to,
    version_dir,
)
from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
    ToolchainUpdateResult,
    YtdlpVersion,
)
from melora.providers.youtube_music_audio import _auto_update_enabled

logger = logging.getLogger(__name__)

AuditRecorder = Callable[[AuditEntry], Awaitable[None]]

_IMAGE_VERSION_TIMEOUT_SECONDS = 20.0

_SWITCH_FAILED_CAUSE = "switching current failed"

_FAILURE_RESULTS = {
    InstallOutcome.PYPI_UNREACHABLE: ToolchainUpdateResult.PYPI_UNREACHABLE,
    InstallOutcome.INSTALL_FAILED: ToolchainUpdateResult.INSTALL_FAILED,
    InstallOutcome.SMOKE_FAILED: ToolchainUpdateResult.SMOKE_FAILED,
}


def read_image_version(run: Run = default_run) -> str:
    """Versión del binario fijado en la imagen, preguntándole al propio binario:
    una constante podría quedar desfasada respecto a la imagen construida."""
    reported = run([str(IMAGE_BINARY_PATH), "--version"], _IMAGE_VERSION_TIMEOUT_SECONDS)
    if reported.returncode != 0:
        raise RuntimeError("image yt-dlp --version failed")
    return canonical_version(reported.stdout.strip())


async def run_update_pass(
    *,
    record_audit: AuditRecorder,
    root: Path = TOOLCHAIN_ROOT,
    fetch: Fetch = default_fetch,
    run: Run = default_run,
    image_version_reader: Callable[[], str] | None = None,
    is_enabled: Callable[[], bool] = _auto_update_enabled,
) -> ToolchainUpdateResult | None:
    """Devuelve el resultado auditado, o `None` si no hubo nada que auditar
    (interruptor apagado, sin novedades o error inesperado ya registrado)."""
    try:
        if not is_enabled():
            logger.info("ytdlp.update_pass skipped: auto update disabled")
            return None
        # Antes de instalar nada: un id inválido no debe dejar un entorno
        # instalado que luego no se pueda probar.
        try:
            video_id = smoke_video_id()
        except ValueError:
            logger.error("ytdlp.update_pass aborted: smoke video id setting is invalid")
            return None
        reader = image_version_reader or (lambda: read_image_version(run))
        return await _update_pass(record_audit, root, fetch, run, reader, video_id)
    except Exception as exc:  # noqa: BLE001 -- la política es justo no propagar.
        logger.error("ytdlp.update_pass aborted: unexpected %s", type(exc).__name__)
        return None


async def _update_pass(
    record_audit: AuditRecorder,
    root: Path,
    fetch: Fetch,
    run: Run,
    image_version_reader: Callable[[], str],
    video_id: str,
) -> ToolchainUpdateResult | None:
    image_version = await asyncio.to_thread(image_version_reader)
    removed = await asyncio.to_thread(remove_incomplete, root)
    if removed:
        logger.info("ytdlp.update_pass removed incomplete environments: %s", removed)
    current = await asyncio.to_thread(current_version, root)
    start_version = current or image_version

    release = await asyncio.to_thread(fetch_release, fetch)
    if isinstance(release, StepResult):
        return await _finish(
            record_audit, start_version, None, _FAILURE_RESULTS[release.outcome], release.cause
        )

    result: ToolchainUpdateResult | None = None
    for action in decide_actions(release.version, image_version, current):
        if action.kind is ActionKind.NOTHING:
            logger.info(
                "ytdlp.update_pass from=%s candidate=%s result=nothing",
                start_version, release.version,
            )
        elif action.kind is ActionKind.INSTALL:
            result = await _install(record_audit, root, run, release, start_version, video_id)
        else:
            await asyncio.to_thread(retire_current, root)
            yanked = action.kind is ActionKind.RETIRE_YANKED
            # Con la retirada por yank el candidato es lo que PyPI ofrece ahora.
            result = await _finish(
                record_audit, start_version,
                release.version if yanked else image_version,
                ToolchainUpdateResult.RETIRED_YANKED if yanked else ToolchainUpdateResult.RETIRED,
                "current is newer than PyPI latest (yanked)" if yanked
                else "image is newer than current",
            )
    return result


async def _install(
    record_audit: AuditRecorder,
    root: Path,
    run: Run,
    release: PypiRelease,
    start_version: str,
    video_id: str,
) -> ToolchainUpdateResult:
    installed = await asyncio.to_thread(install_environment, root, release, run)
    if installed.outcome is not InstallOutcome.OK:
        return await _finish(
            record_audit, start_version, release.version,
            _FAILURE_RESULTS[installed.outcome], installed.cause,
        )
    smoked = await asyncio.to_thread(
        smoke_test, root, release.version, video_id, run
    )
    if smoked.outcome is not InstallOutcome.OK:
        await asyncio.to_thread(shutil.rmtree, version_dir(root, release.version), True)
        return await _finish(
            record_audit, start_version, release.version,
            _FAILURE_RESULTS[smoked.outcome], smoked.cause,
        )
    try:
        await asyncio.to_thread(switch_to, root, release.version)
    except OSError as exc:
        # Sin esto el directorio quedaría con `.ready` sin ser `current`.
        logger.error("ytdlp.update_pass switch failed: %s", type(exc).__name__)
        await asyncio.to_thread(shutil.rmtree, version_dir(root, release.version), True)
        return await _finish(
            record_audit, start_version, release.version,
            ToolchainUpdateResult.INSTALL_FAILED, _SWITCH_FAILED_CAUSE,
        )
    return await _finish(
        record_audit, start_version, release.version, ToolchainUpdateResult.SWITCHED, "installed"
    )


async def _finish(
    record_audit: AuditRecorder,
    start_version: str,
    candidate: str | None,
    result: ToolchainUpdateResult,
    cause: str,
) -> ToolchainUpdateResult:
    logger.info(
        "ytdlp.update_pass from=%s candidate=%s result=%s cause=%s",
        start_version, candidate, result.value, cause,
    )
    succeeded = result in (
        ToolchainUpdateResult.SWITCHED,
        ToolchainUpdateResult.RETIRED,
        ToolchainUpdateResult.RETIRED_YANKED,
    )
    try:
        await record_audit(
            AuditEntry(
                action=AuditAction.TOOLCHAIN_YTDLP_UPDATE,
                outcome=AuditOutcome.SUCCEEDED if succeeded else AuditOutcome.FAILED,
                actor=AuditActor.system(),
                change_summary=ChangeSummary.toolchain_update(
                    YtdlpVersion(start_version),
                    YtdlpVersion(candidate) if candidate else None,
                    result,
                ),
                reason=cause,
            )
        )
    except Exception as exc:  # noqa: BLE001 -- un fallo de auditoría no deshace la pasada.
        logger.error("ytdlp.update_pass audit write failed: %s", type(exc).__name__)
    return result
