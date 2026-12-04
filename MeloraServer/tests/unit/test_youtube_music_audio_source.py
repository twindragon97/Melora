"""El adaptador de yt-dlp: el parseo, y solo el parseo -- sin red.

ADR-0010 §3.5 exige yt-dlp como subproceso; estas pruebas nunca lo ejecutan
de verdad, lo sustituyen por un doble que devuelve líneas de `stdout`/`stderr`
grabadas (`m13-download.md` §4.4 y §4.5). Lo que se prueba es exactamente
donde está el riesgo: que `NA` se trate como ausencia y no como cero, y que
los tres patrones medidos de `stderr` se clasifiquen como se decidió --
incluido que lo desconocido caiga en `upstream_changed`, nunca en
`transient`.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from melora.acquisition.models import FailureClass, SchedulerOutcome
from melora.acquisition.settings import PreferredSourceFormat
from melora.providers.audio_source import AcquisitionRequest, AudioSourceError
from melora.providers.youtube_music_audio import (
    YouTubeMusicAudioSource,
    _FORMAT_SELECTORS,
    _classify_stderr,
    _parse_codec_line,
    _parse_final_line,
    _parse_progress_line,
    _IMAGE_DENO_PATH,
    _resolve_binary_path,
)

_VIDEO_ID = "iKLU7z_xdYQ"

# Los tres textos medidos contra la imagen del worker (m13-download.md §4.5).
# Se fijan aquí literalmente: el día que yt-dlp cambie el texto, lo que tiene
# que ponerse rojo es esta prueba, no una descarga en producción.
_STDERR_INEXISTENTE = f"ERROR: [youtube] {_VIDEO_ID}: This video is unavailable"
_STDERR_MALFORMADO = (
    "ERROR: [youtube:truncated_id] abc123: Incomplete YouTube ID abc123. "
    "URL https://www.youtube.com/watch?v=abc123 looks truncated."
)
_STDERR_HOST_INALCANZABLE = (
    "ERROR: [generic] Unable to download webpage: <urlopen error "
    "[Errno -2] Name or service not known> (caused by "
    "TransportError('...'))"
)
_STDERR_DESCONOCIDO = "ERROR: [youtube] algo que yt-dlp nunca ha dicho antes"

# Los tres patrones que `m13-download.md` §4.5.1 añade porque no son
# "desconocidos": dos estaban en la tabla de ADR-0005 §8 y el 403 se midió
# en vivo contra el toolchain real (texto literal de esa medición).
_STDERR_403_ANTIBOT = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
_STDERR_429_RATE_LIMITED = "ERROR: [youtube] HTTP Error 429: Too Many Requests"
_STDERR_BLOQUEO_GEOGRAFICO = (
    "ERROR: [youtube] iKLU7z_xdYQ: Video unavailable. This video is "
    "not available in your country"
)

# Medido 2026-10-11 probando el orden de `player_client` de Downtify: con
# esos clientes `bestaudio` no tiene ningún formato sólo-audio que ofrecer.
_STDERR_FORMATO_NO_DISPONIBLE = (
    f"ERROR: [youtube] {_VIDEO_ID}: Requested format is not available.\n"
    "Use --list-formats for a list of available formats"
)

# Tabla de ADR-0005 §8, fila `Forbidden`: anti-bot persistente, no el 403
# pasajero. El remedio es revisar credenciales de instancia (D-29, M24b).
_STDERR_ANTIBOT_PERSISTENTE = (
    "ERROR: [youtube] {}: Sign in to confirm you're not a bot. Use "
    "--cookies-from-browser or --cookies for the authentication info."
).format(_VIDEO_ID)

# El caso que importa de verdad: el aviso de anti-bot persistente puede
# llegar en el mismo `stderr` que un 403 -- debe mandar el mensaje
# específico (`FORBIDDEN`), no el código HTTP genérico (`RATE_LIMITED`).
_STDERR_ANTIBOT_PERSISTENTE_CON_403 = (
    _STDERR_ANTIBOT_PERSISTENTE + "\n" + _STDERR_403_ANTIBOT
)


class _FakeStdout:
    """Imita `StreamReader` lo suficiente para `async for line in stdout`."""

    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)

    def __aiter__(self) -> "_FakeStdout":
        return self

    async def __anext__(self) -> bytes:
        if not self._lines:
            raise StopAsyncIteration
        return self._lines.pop(0)


class _FakeStderr:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self) -> bytes:
        return self._data


class _FakeProcess:
    def __init__(
        self,
        *,
        stdout_lines: list[bytes],
        stderr_data: bytes,
        returncode: int,
        stdout_full: bytes | None = None,
    ) -> None:
        # `stdout_full` es lo que devuelve `communicate()` (lo usa `probe`,
        # que lee de una sola vez); `stdout_lines` es lo que itera `acquire`
        # línea a línea. Normalmente coinciden -- se permite separarlos para
        # las pruebas de `probe`, que no construyen líneas `PROG|`/`FINAL|`.
        self._stdout_full = stdout_full if stdout_full is not None else b"".join(stdout_lines)
        self._stderr_data = stderr_data
        self.returncode = returncode
        self.stdout = _FakeStdout(stdout_lines)
        self.stderr = _FakeStderr(stderr_data)

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout_full, self._stderr_data

    async def wait(self) -> int:
        return self.returncode


class _HangingStdout:
    """Nunca produce una línea: el cuelgue real que motiva el plazo global
    de intento (m13-download.md §4.6) -- un yt-dlp que dejó de escribir
    progreso sin cerrar su stdout, no uno que lanzó un error."""

    def __aiter__(self) -> "_HangingStdout":
        return self

    async def __anext__(self) -> bytes:
        await asyncio.Event().wait()
        raise AssertionError("no debería llegar aquí")  # pragma: no cover


class _KillableHangingProcess:
    """Como `_FakeProcess`, pero su stdout cuelga y registra si `kill()` se
    llamó -- lo que usa la prueba del plazo global para comprobar que
    cancelar `acquire()` también mata al subproceso, no sólo deja de
    esperarlo (ver el comentario de `except asyncio.CancelledError` en
    `acquire()`)."""

    def __init__(self) -> None:
        self.stdout = _HangingStdout()
        self.stderr = _FakeStderr(b"")
        self.returncode: int | None = None
        self.killed = False

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        while self.returncode is None:
            await asyncio.sleep(0)
        return self.returncode


def _patch_subprocess(
    monkeypatch: pytest.MonkeyPatch,
    process: _FakeProcess,
    *,
    kwargs_sink: list[dict[str, object]] | None = None,
) -> list[tuple]:
    """Sustituye `asyncio.create_subprocess_exec` y devuelve la lista de
    llamadas (argv capturado) para que la prueba pueda inspeccionar los flags.

    `kwargs_sink`, si se da, recibe además los `kwargs` de cada llamada (p.
    ej. `env=`) -- lo usan las pruebas de H-1, que no necesitan el argv."""
    calls: list[tuple] = []

    async def _fake_create_subprocess_exec(*args: object, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        if kwargs_sink is not None:
            kwargs_sink.append(kwargs)
        return process

    import asyncio as asyncio_module

    monkeypatch.setattr(
        asyncio_module, "create_subprocess_exec", _fake_create_subprocess_exec
    )
    return calls


# --- _classify_stderr: los tres patrones medidos + lo desconocido ----------


def test_clasifica_id_inexistente_como_not_found() -> None:
    assert _classify_stderr(_STDERR_INEXISTENTE).failure_class is FailureClass.NOT_FOUND


def test_clasifica_id_malformado_como_not_found() -> None:
    assert _classify_stderr(_STDERR_MALFORMADO).failure_class is FailureClass.NOT_FOUND


def test_clasifica_host_inalcanzable_como_transient() -> None:
    assert _classify_stderr(_STDERR_HOST_INALCANZABLE).failure_class is FailureClass.TRANSIENT


def test_un_patron_desconocido_es_upstream_changed_y_no_transient() -> None:
    """La decisión deliberada de ADR-0005 §8: lo que no se reconoce no se
    reintenta en silencio, se marca como rotura y levanta alarma."""
    assert _classify_stderr(_STDERR_DESCONOCIDO).failure_class is FailureClass.UPSTREAM_CHANGED


# --- _classify_stderr: los tres patrones de m13-download.md §4.5.1 ---------
# No son "desconocidos": caían en upstream_changed por error, no por diseño.


def test_clasifica_403_anti_bot_como_rate_limited_y_no_upstream_changed() -> None:
    """El caso que más importa (§4.5.1): un 403 anti-bot es pasajero --
    reintentando sin cambiar nada, la descarga bajó. `upstream_changed` lo
    dejaría muerto para siempre y levantaría una alarma de salud falsa."""
    assert _classify_stderr(_STDERR_403_ANTIBOT).failure_class is FailureClass.RATE_LIMITED


def test_clasifica_429_como_rate_limited() -> None:
    assert _classify_stderr(_STDERR_429_RATE_LIMITED).failure_class is FailureClass.RATE_LIMITED


def test_clasifica_bloqueo_geografico_como_forbidden() -> None:
    assert _classify_stderr(_STDERR_BLOQUEO_GEOGRAFICO).failure_class is FailureClass.FORBIDDEN


def test_los_tres_patrones_antiguos_siguen_clasificandose_igual() -> None:
    """Regresión del orden de evaluación: añadir los tres patrones nuevos no
    puede desplazar a los tres medidos antes (m13-download.md §4.5)."""
    assert _classify_stderr(_STDERR_INEXISTENTE).failure_class is FailureClass.NOT_FOUND
    assert _classify_stderr(_STDERR_MALFORMADO).failure_class is FailureClass.NOT_FOUND
    assert _classify_stderr(_STDERR_HOST_INALCANZABLE).failure_class is FailureClass.TRANSIENT


# --- _classify_stderr: formato ausente y anti-bot persistente --------------
# Los dos patrones señalados como "vistos y no tocados" en el informe
# anterior, ahora con respaldo: el primero medido en esta sesión, el
# segundo ya estaba en la tabla de ADR-0005 §8.


def test_clasifica_formato_no_disponible_como_not_found() -> None:
    """`bestaudio` a secas (m13-download.md §4.1) puede no tener nada que
    ofrecer para un vídeo concreto: no es yt-dlp roto, es esa pista sin
    audio disponible -- igual que un id inexistente."""
    assert _classify_stderr(_STDERR_FORMATO_NO_DISPONIBLE).failure_class is FailureClass.NOT_FOUND


def test_clasifica_antibot_persistente_como_forbidden() -> None:
    """Tabla de ADR-0005 §8: anti-bot persistente es terminal y pide revisar
    credenciales de instancia (D-29), no reintentar."""
    assert _classify_stderr(_STDERR_ANTIBOT_PERSISTENTE).failure_class is FailureClass.FORBIDDEN


def test_antibot_persistente_manda_sobre_el_403_en_el_mismo_stderr() -> None:
    """El caso que más importa de este par: si el aviso de anti-bot
    persistente y un `HTTP Error 403` aparecen juntos en el mismo `stderr`,
    gana el mensaje específico (`FORBIDDEN`) -- no el código HTTP genérico
    (`RATE_LIMITED`). Confundirlos sería reintentar cinco veces y rendirse
    en vez de avisar al admin que faltan credenciales."""
    assert (
        _classify_stderr(_STDERR_ANTIBOT_PERSISTENTE_CON_403).failure_class is FailureClass.FORBIDDEN
    )


def test_los_cinco_patrones_anteriores_siguen_clasificandose_igual() -> None:
    """Regresión del orden de evaluación: los dos patrones nuevos no pueden
    desplazar a ninguno de los cinco ya medidos."""
    assert _classify_stderr(_STDERR_INEXISTENTE).failure_class is FailureClass.NOT_FOUND
    assert _classify_stderr(_STDERR_MALFORMADO).failure_class is FailureClass.NOT_FOUND
    assert _classify_stderr(_STDERR_403_ANTIBOT).failure_class is FailureClass.RATE_LIMITED
    assert _classify_stderr(_STDERR_429_RATE_LIMITED).failure_class is FailureClass.RATE_LIMITED
    assert _classify_stderr(_STDERR_BLOQUEO_GEOGRAFICO).failure_class is FailureClass.FORBIDDEN
    assert _classify_stderr(_STDERR_HOST_INALCANZABLE).failure_class is FailureClass.TRANSIENT


# --- Parseo de progreso: NA es ausencia, nunca cero -------------------------


def test_na_se_parsea_como_ausencia_no_como_cero() -> None:
    linea = "PROG|downloading|1024|2332762|NA|537879.435942392|4"
    progreso = _parse_progress_line(linea)
    assert progreso is not None
    assert progreso.downloaded_bytes == 1024
    assert progreso.total_bytes == 2332762
    assert progreso.speed_bps == pytest.approx(537879.435942392)
    assert progreso.eta_s == 4


def test_total_bytes_na_cae_al_estimado() -> None:
    linea = "PROG|downloading|1024|NA|2332762|NA|NA"
    progreso = _parse_progress_line(linea)
    assert progreso is not None
    assert progreso.total_bytes == 2332762
    assert progreso.speed_bps is None
    assert progreso.eta_s is None


def test_linea_que_no_empieza_por_prog_se_ignora() -> None:
    assert _parse_progress_line("[youtube] Extracting URL: ...") is None


def test_parse_final_line_extrae_la_ruta() -> None:
    assert _parse_final_line("FINAL|/tmp/pg/a.webm") == Path("/tmp/pg/a.webm")
    assert _parse_final_line("algo que no es FINAL") is None


# --- Resolución del binario --------------------------------------------------


def _install_current(
    root: Path, version: str = "2026.9.1", *, ready: bool = True
) -> Path:
    """Disposición real: `<root>/<versión>/bin/yt-dlp` y `current` relativo."""
    version_dir = root / version
    (version_dir / "bin").mkdir(parents=True)
    (version_dir / "bin" / "yt-dlp").write_text("")
    if ready:
        (version_dir / ".ready").touch()
    (root / "current").symlink_to(version, target_is_directory=True)
    return version_dir / "bin" / "yt-dlp"


def _use_root(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr("melora.providers.youtube_music_audio._TOOLCHAIN_ROOT", root)


def test_resuelve_a_current_cuando_existe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MELORA_YTDLP_AUTO_UPDATE", raising=False)
    root = tmp_path / "ytdlp"
    root.mkdir()
    current_bin = _install_current(root)
    _use_root(monkeypatch, root)
    assert _resolve_binary_path(None) == Path(os.path.realpath(current_bin))


def test_se_ejecuta_la_ruta_resuelta_no_la_del_enlace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MELORA_YTDLP_AUTO_UPDATE", raising=False)
    root = tmp_path / "ytdlp"
    root.mkdir()
    link_bin = _install_current(root)
    real_bin = link_bin.with_name("yt-dlp-real")
    link_bin.rename(real_bin)
    link_bin.symlink_to(real_bin.name)  # bin/yt-dlp -> bin/yt-dlp-real, dentro del destino
    _use_root(monkeypatch, root)

    resolved = _resolve_binary_path(None)

    assert resolved == Path(os.path.realpath(real_bin))
    assert resolved.name == "yt-dlp-real"


@pytest.mark.parametrize("value", ["false", "0", "no", "FALSE", " No "])
def test_con_actualizacion_apagada_se_ignora_current(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    _install_current(tmp_path)
    _use_root(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", value)

    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


@pytest.mark.parametrize("value", ["true", "1", "yes", ""])
def test_con_actualizacion_encendida_se_usa_current(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current_bin = _install_current(tmp_path)
    _use_root(monkeypatch, tmp_path)
    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", value)

    assert _resolve_binary_path(None) == Path(os.path.realpath(current_bin))


def test_cae_a_la_imagen_cuando_current_no_existe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_root(monkeypatch, tmp_path / "no-existe")
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


def test_current_sin_ready_cae_a_la_imagen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    _install_current(tmp_path, ready=False)
    _use_root(monkeypatch, tmp_path)
    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


def test_current_con_nombre_que_no_es_version_cae_a_la_imagen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    _install_current(tmp_path, version="evil")
    _use_root(monkeypatch, tmp_path)
    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


def test_current_con_enlace_absoluto_fuera_de_la_raiz_cae_a_la_imagen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    root = tmp_path / "ytdlp"
    root.mkdir()
    outside = tmp_path / "2099.1.1"
    (outside / "bin").mkdir(parents=True)
    (outside / "bin" / "yt-dlp").write_text("")
    (outside / ".ready").touch()
    (root / "current").symlink_to(outside, target_is_directory=True)
    _use_root(monkeypatch, root)
    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


def test_current_con_binario_que_es_enlace_hacia_fuera_cae_a_la_imagen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.providers.youtube_music_audio import _IMAGE_BINARY_PATH

    root = tmp_path / "ytdlp"
    root.mkdir()
    version_dir = root / "2026.9.1"
    (version_dir / "bin").mkdir(parents=True)
    (version_dir / ".ready").touch()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("")
    (version_dir / "bin" / "yt-dlp").symlink_to(elsewhere)
    (root / "current").symlink_to("2026.9.1", target_is_directory=True)
    _use_root(monkeypatch, root)
    assert _resolve_binary_path(None) == _IMAGE_BINARY_PATH


def test_override_explicito_gana_a_todo(tmp_path: Path) -> None:
    override = tmp_path / "otro" / "yt-dlp"
    assert _resolve_binary_path(override) == override


# --- acquire(): argv, progreso y clasificación de errores -------------------


async def test_acquire_pide_aac_por_defecto_y_nunca_bestaudio_best(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[
            b"PROG|downloading|1024|2332762|NA|537879.4|4\n",
            b"FINAL|/tmp/pg/a.webm\n",
        ],
        stderr_data=b"",
        returncode=0,
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    progresos = []
    result = await source.acquire(
        AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path),
        on_progress=progresos.append,
    )

    assert result.file_path == Path("/tmp/pg/a.webm")
    assert len(progresos) == 1
    assert progresos[0].downloaded_bytes == 1024

    assert len(calls) == 1
    argv = calls[0]
    assert "-f" in argv
    format_index = argv.index("-f")
    assert argv[format_index + 1] == "bestaudio[ext=m4a][acodec=mp4a.40.2]/bestaudio"
    assert "bestaudio/best" not in argv
    # Downtify debilita TLS y descarga un solver remoto; D-48, ADR-0010 §4.3
    # y .claude/rules/security.md lo prohíben -- esta prueba falla si alguien
    # los reintroduce.
    assert "--no-check-certificate" not in argv
    assert not any("nocheckcertificate" in str(arg) for arg in argv)
    assert not any("remote_components" in str(arg) for arg in argv)
    assert not any("ejs" in str(arg) for arg in argv)
    # El vídeo va tras "--", nunca como argumento de cookies/credenciales.
    assert argv[-1] == f"https://www.youtube.com/watch?v={_VIDEO_ID}"
    assert argv[-2] == "--"


async def test_acquire_incluye_los_flags_de_robustez_medidos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    argv = list(calls[0])
    for flag, value in (
        ("--retries", "10"),
        ("--fragment-retries", "10"),
        ("--extractor-retries", "3"),
        ("--socket-timeout", "30"),
        ("--sleep-requests", "1"),
    ):
        idx = argv.index(flag)
        assert argv[idx + 1] == value
    assert "--no-playlist" in argv
    assert "--progress" in argv
    assert "--newline" in argv


async def test_acquire_sin_final_y_returncode_cero_es_upstream_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Caso defensivo que no se ha medido nunca: éxito según yt-dlp pero sin
    línea `FINAL|`. No se inventa un fichero -- se trata como una forma de
    salida que no se reconoce."""
    process = _FakeProcess(stdout_lines=[b"algo raro\n"], stderr_data=b"", returncode=0)
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    with pytest.raises(AudioSourceError) as excinfo:
        await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))
    assert excinfo.value.failure_class is FailureClass.UPSTREAM_CHANGED


@pytest.mark.parametrize(
    ("stderr_text", "expected"),
    [
        (_STDERR_INEXISTENTE, FailureClass.NOT_FOUND),
        (_STDERR_MALFORMADO, FailureClass.NOT_FOUND),
        (_STDERR_HOST_INALCANZABLE, FailureClass.TRANSIENT),
        (_STDERR_DESCONOCIDO, FailureClass.UPSTREAM_CHANGED),
    ],
)
async def test_acquire_propaga_la_clasificacion_del_fallo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stderr_text: str,
    expected: FailureClass,
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=stderr_text.encode("utf-8"), returncode=1
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    with pytest.raises(AudioSourceError) as excinfo:
        await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))
    assert excinfo.value.failure_class is expected


async def test_acquire_crea_el_directorio_de_destino_si_falta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))
    destino = tmp_path / "trabajo" / "job-1"

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=destino))

    assert destino.is_dir()


async def test_acquire_mata_el_subproceso_si_lo_cancela_el_plazo_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El plazo global de intento vive en `worker.py` (`asyncio.wait_for`
    alrededor de esta llamada) y cancela esta corutina cuando yt-dlp no
    avanza. Lo que este módulo tiene que garantizar es que, al recibir esa
    cancelación, no deja el subproceso huérfano.

    Mutación que esto detecta: quitar el `except asyncio.CancelledError` de
    `acquire()` (o vaciarlo de su `process.kill()`) deja `process.killed` en
    `False` -- la cancelación seguiría propagando sin tocar al hijo, que es
    exactamente el hueco que `m13-download.md` §4.6 describe.
    """
    process = _KillableHangingProcess()

    async def _fake_create_subprocess_exec(*args: object, **kwargs: object) -> _KillableHangingProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_create_subprocess_exec)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    task = asyncio.ensure_future(
        source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))
    )
    # Una sola vuelta del bucle de eventos basta para que `acquire()` cree el
    # subproceso y se quede esperando en el `gather` de las dos tuberías --
    # el punto exacto en el que un yt-dlp colgado se queda para siempre.
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)

    assert process.killed is True


# --- probe(): gratis, y disponibilidad como respuesta legítima --------------


async def test_probe_disponible_da_id_y_duracion_sin_bajar_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        stdout_lines=[],
        stderr_data=b"",
        returncode=0,
        stdout_full=f"{_VIDEO_ID}|212".encode("utf-8"),
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    result = await source.probe(_VIDEO_ID)

    assert result.available is True
    assert result.duration_s == 212
    argv = calls[0]
    assert "--simulate" in argv
    assert "-f" not in argv  # probe no pide ningun formato: no descarga nada
    assert "-o" not in argv


async def test_probe_duracion_na_es_none_no_cero(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _FakeProcess(
        stdout_lines=[],
        stderr_data=b"",
        returncode=0,
        stdout_full=f"{_VIDEO_ID}|NA".encode("utf-8"),
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    result = await source.probe(_VIDEO_ID)

    assert result.available is True
    assert result.duration_s is None


@pytest.mark.parametrize("stderr_text", [_STDERR_INEXISTENTE, _STDERR_MALFORMADO])
async def test_probe_responde_no_disponible_sin_lanzar(
    monkeypatch: pytest.MonkeyPatch, stderr_text: str
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=stderr_text.encode("utf-8"), returncode=1
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    result = await source.probe(_VIDEO_ID)

    assert result.available is False
    assert result.duration_s is None


@pytest.mark.parametrize(
    ("stderr_text", "expected"),
    [
        (_STDERR_HOST_INALCANZABLE, FailureClass.TRANSIENT),
        (_STDERR_DESCONOCIDO, FailureClass.UPSTREAM_CHANGED),
    ],
)
async def test_probe_lanza_cuando_no_puede_determinar_disponibilidad(
    monkeypatch: pytest.MonkeyPatch, stderr_text: str, expected: FailureClass
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=stderr_text.encode("utf-8"), returncode=1
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    with pytest.raises(AudioSourceError) as excinfo:
        await source.probe(_VIDEO_ID)
    assert excinfo.value.failure_class is expected


# --- H-1 (auditoría de seguridad M13): el subproceso no hereda secretos -----


async def test_probe_y_acquire_pasan_env_explicito_sin_variables_melora(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Confirmado ejecutando un hijo real y preguntándole qué veía (ver el
    docstring de `minimal_subprocess_env`): sin `env=` explícito,
    `create_subprocess_exec` pasa `os.environ` entero, y el proceso worker
    tiene ahí `MELORA_DB_WORKER_PASSWORD`. Esta prueba fija la regresión para
    las dos llamadas de este módulo (`probe` y `acquire`): ninguna variable
    `MELORA_*` -- la que exista hoy o la que alguien añada mañana -- puede
    llegar al `env` que se pasa al subproceso.
    """
    monkeypatch.setenv("MELORA_DB_WORKER_PASSWORD", "x" * 32)
    monkeypatch.setenv("MELORA_SECRET_KEY", "y" * 44)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    probe_process = _FakeProcess(
        stdout_lines=[],
        stderr_data=b"",
        returncode=0,
        stdout_full=f"{_VIDEO_ID}|212".encode("utf-8"),
    )
    probe_kwargs: list[dict[str, object]] = []
    _patch_subprocess(monkeypatch, probe_process, kwargs_sink=probe_kwargs)
    await source.probe(_VIDEO_ID)

    acquire_process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    acquire_kwargs: list[dict[str, object]] = []
    _patch_subprocess(monkeypatch, acquire_process, kwargs_sink=acquire_kwargs)
    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    for kwargs_calls, label in ((probe_kwargs, "probe"), (acquire_kwargs, "acquire")):
        assert len(kwargs_calls) == 1
        passed_env = kwargs_calls[0].get("env")
        assert passed_env is not None, (
            f"{label}: falta env= explícito; el hijo heredaría os.environ entero"
        )
        assert isinstance(passed_env, dict)
        leaked = [key for key in passed_env if key.startswith("MELORA_")]
        assert leaked == [], f"{label}: variables MELORA_* filtradas al subproceso: {leaked}"


# --- acquisition.preferred_source_format (ADR-0008 §4.4, D-70) --------------


def test_el_valor_de_fabrica_del_adaptador_es_aac() -> None:
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    assert source._preferred_source_format is PreferredSourceFormat.AAC


def test_hay_un_selector_por_cada_valor_del_ajuste() -> None:
    assert set(_FORMAT_SELECTORS) == set(PreferredSourceFormat)


@pytest.mark.parametrize("preferred", list(PreferredSourceFormat))
def test_ningun_selector_cae_a_best_ni_fija_un_itag(
    preferred: PreferredSourceFormat,
) -> None:
    """`/best` baja un `.mp4` con vídeo pegado (m13-download.md §4.1); y un
    `itag` fijado a mano (`-f 140`) se rompe en cuanto la fuente renumera."""
    selector = _FORMAT_SELECTORS[preferred]

    assert selector.endswith("bestaudio")
    assert "/best/" not in f"{selector}/"
    assert not any(itag in selector for itag in ("139", "140", "141", "251"))


def test_el_selector_aac_exige_aac_lc_y_no_solo_m4a() -> None:
    """El formato `139` es M4A pero HE-AAC a 49 kbps (`mp4a.40.5`). Con solo
    `ext=m4a` ganaba cuando faltaba el `140`; el códec exacto lo excluye."""
    selector = _FORMAT_SELECTORS[PreferredSourceFormat.AAC]

    assert "[acodec=mp4a.40.2]" in selector
    assert "[ext=m4a]" in selector
    assert "mp4a.40.5" not in selector


def test_el_selector_opus_pide_opus_con_respaldo() -> None:
    assert (
        _FORMAT_SELECTORS[PreferredSourceFormat.OPUS]
        == "bestaudio[acodec=opus]/bestaudio"
    )


def test_el_selector_auto_es_el_bestaudio_de_antes() -> None:
    assert _FORMAT_SELECTORS[PreferredSourceFormat.AUTO] == "bestaudio"


@pytest.mark.parametrize("preferred", list(PreferredSourceFormat))
async def test_acquire_pasa_a_yt_dlp_el_selector_del_ajuste(
    preferred: PreferredSourceFormat, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.m4a\n", b"CODEC|mp4a.40.2|m4a\n"],
        stderr_data=b"",
        returncode=0,
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(
        binary_path=Path("/fake/yt-dlp"), preferred_source_format=preferred
    )

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    argv = list(calls[0])
    assert argv[argv.index("-f") + 1] == _FORMAT_SELECTORS[preferred]
    # Se pregunta a yt-dlp qué stream bajó, para poder avisar del respaldo.
    assert "after_move:CODEC|%(acodec)s|%(ext)s" in argv


def test_parse_codec_line_extrae_codec_y_contenedor() -> None:
    assert _parse_codec_line("CODEC|mp4a.40.2|m4a") == ("mp4a.40.2", "m4a")


@pytest.mark.parametrize(
    "line", ["FINAL|/tmp/a.m4a", "CODEC|solo-un-campo", "CODEC|a|b|c", ""]
)
def test_parse_codec_line_ignora_lo_que_no_es_suyo(line: str) -> None:
    assert _parse_codec_line(line) is None


async def _acquire_con_stream(
    preferred: PreferredSourceFormat,
    stdout_lines: list[bytes],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    process = _FakeProcess(stdout_lines=stdout_lines, stderr_data=b"", returncode=0)
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(
        binary_path=Path("/fake/yt-dlp"), preferred_source_format=preferred
    )
    result = await source.acquire(
        AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path)
    )
    return result.file_path


async def test_aac_cumplido_no_deja_aviso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING")

    await _acquire_con_stream(
        PreferredSourceFormat.AAC,
        [b"FINAL|/tmp/pg/a.m4a\n", b"CODEC|mp4a.40.2|m4a\n"],
        tmp_path,
        monkeypatch,
    )

    assert caplog.records == []


async def test_sin_aac_se_descarga_lo_mejor_avisa_nombrando_la_pista_y_no_falla(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING")

    file_path = await _acquire_con_stream(
        PreferredSourceFormat.AAC,
        [b"FINAL|/tmp/pg/a.webm\n", b"CODEC|opus|webm\n"],
        tmp_path,
        monkeypatch,
    )

    assert file_path == Path("/tmp/pg/a.webm")
    assert len(caplog.records) == 1
    mensaje = caplog.records[0].getMessage()
    assert _VIDEO_ID in mensaje
    assert "opus" in mensaje
    assert "D-70bis" in mensaje


async def test_he_aac_no_cuenta_como_aac_cumplido(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Si lo único que había era el `139` (M4A, HE-AAC 49 kbps), el respaldo lo
    baja, pero eso no es haber cumplido `aac`: el aviso tiene que salir."""
    caplog.set_level("WARNING")

    await _acquire_con_stream(
        PreferredSourceFormat.AAC,
        [b"FINAL|/tmp/pg/a.m4a\n", b"CODEC|mp4a.40.5|m4a\n"],
        tmp_path,
        monkeypatch,
    )

    assert len(caplog.records) == 1
    assert "mp4a.40.5" in caplog.records[0].getMessage()


async def test_aac_sin_informe_del_stream_avisa_que_no_pudo_comprobarlo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING")

    await _acquire_con_stream(
        PreferredSourceFormat.AAC, [b"FINAL|/tmp/pg/a.m4a\n"], tmp_path, monkeypatch
    )

    assert len(caplog.records) == 1
    assert _VIDEO_ID in caplog.records[0].getMessage()


async def test_opus_cumplido_no_avisa_e_incumplido_si(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING")

    await _acquire_con_stream(
        PreferredSourceFormat.OPUS,
        [b"FINAL|/tmp/pg/a.webm\n", b"CODEC|opus|webm\n"],
        tmp_path,
        monkeypatch,
    )
    assert caplog.records == []

    await _acquire_con_stream(
        PreferredSourceFormat.OPUS,
        [b"FINAL|/tmp/pg/a.m4a\n", b"CODEC|mp4a.40.2|m4a\n"],
        tmp_path,
        monkeypatch,
    )
    assert len(caplog.records) == 1


async def test_auto_nunca_avisa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING")

    await _acquire_con_stream(
        PreferredSourceFormat.AUTO,
        [b"FINAL|/tmp/pg/a.webm\n", b"CODEC|opus|webm\n"],
        tmp_path,
        monkeypatch,
    )
    await _acquire_con_stream(
        PreferredSourceFormat.AUTO, [b"FINAL|/tmp/pg/a.webm\n"], tmp_path, monkeypatch
    )

    assert caplog.records == []


async def test_acquire_le_dice_a_ytdlp_donde_esta_deno_de_la_imagen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp"))

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    argv = list(calls[0])
    assert argv[argv.index("--js-runtimes") + 1] == f"deno:{_IMAGE_DENO_PATH}"


async def test_probe_le_dice_a_ytdlp_donde_esta_deno_de_la_imagen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=b"", returncode=0,
        stdout_full=f"{_VIDEO_ID}|120\n".encode(),
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp"))

    await source.probe(_VIDEO_ID)

    argv = list(calls[0])
    assert argv[argv.index("--js-runtimes") + 1] == f"deno:{_IMAGE_DENO_PATH}"


async def test_acquire_usa_la_cache_escribible_del_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp"))

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    argv = list(calls[0])
    assert argv[argv.index("--cache-dir") + 1] == str(Path("/data/cache/yt-dlp"))


async def test_probe_usa_la_cache_escribible_del_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=b"", returncode=0,
        stdout_full=f"{_VIDEO_ID}|120\n".encode(),
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp"))

    await source.probe(_VIDEO_ID)

    argv = list(calls[0])
    assert argv[argv.index("--cache-dir") + 1] == str(Path("/data/cache/yt-dlp"))


async def test_deno_es_el_de_la_imagen_aunque_el_binario_sea_current(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=b"", returncode=0,
        stdout_full=f"{_VIDEO_ID}|120\n".encode(),
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(
        binary_path=Path("/data/toolchain/ytdlp/current/bin/yt-dlp")
    )

    await source.probe(_VIDEO_ID)

    argv = list(calls[0])
    assert argv[argv.index("--js-runtimes") + 1] == "deno:" + str(_IMAGE_DENO_PATH)
    assert "current" not in argv[argv.index("--js-runtimes") + 1]


async def test_probe_ignora_configuracion_y_componentes_remotos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=b"", returncode=0,
        stdout_full=f"{_VIDEO_ID}|120\n".encode(),
    )
    calls = _patch_subprocess(monkeypatch, process)

    await YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp")).probe(_VIDEO_ID)

    argv = list(calls[0])
    assert "--ignore-config" in argv
    assert "--no-remote-components" in argv


async def test_acquire_ignora_configuracion_y_componentes_remotos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[b"FINAL|/tmp/pg/a.webm\n"], stderr_data=b"", returncode=0
    )
    calls = _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/env/bin/yt-dlp"))

    await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))

    argv = list(calls[0])
    assert "--ignore-config" in argv
    assert "--no-remote-components" in argv


def test_off_tambien_apaga_la_actualizacion(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.providers.youtube_music_audio import _auto_update_enabled

    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", " OFF ")
    assert _auto_update_enabled() is False


def test_valor_desconocido_enciende_y_deja_aviso_truncado(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import melora.providers.youtube_music_audio as module
    from melora.providers.youtube_music_audio import _auto_update_enabled

    monkeypatch.setattr(module, "_unknown_switch_value_warned", False)
    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", "desactivado-por-favor-ahora-mismo")
    with caplog.at_level("WARNING"):
        assert _auto_update_enabled() is True
    assert "desactivado-por-favo" in caplog.text
    assert "desactivado-por-favor" not in caplog.text


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", ""])
def test_valores_conocidos_encendidos_no_dejan_aviso(
    value: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from melora.providers.youtube_music_audio import _auto_update_enabled

    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", value)
    with caplog.at_level("WARNING"):
        assert _auto_update_enabled() is True
    assert caplog.text == ""


def test_valor_desconocido_avisa_una_sola_vez_por_proceso(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import melora.providers.youtube_music_audio as module

    monkeypatch.setattr(module, "_unknown_switch_value_warned", False)
    monkeypatch.setenv("MELORA_YTDLP_AUTO_UPDATE", "quizas")
    with caplog.at_level("WARNING"):
        module._auto_update_enabled()
        module._auto_update_enabled()
    assert caplog.text.count("valor no reconocido") == 1


# --- _classify_stderr: la señal al freno (ADR-0028 §4.1) y el anclaje a `ERROR:` ---

_TEXTOS_DE_LA_TABLA = [
    ("HTTP Error 429: Too Many Requests", FailureClass.RATE_LIMITED, SchedulerOutcome.RATE_LIMITED),
    ("HTTP Error 403: Forbidden", FailureClass.RATE_LIMITED, SchedulerOutcome.RATE_LIMITED),
    ("HTTP Error 402: Payment Required", FailureClass.RATE_LIMITED, SchedulerOutcome.RATE_LIMITED),
    (
        "This content isn't available, try again later",
        FailureClass.RATE_LIMITED,
        SchedulerOutcome.RATE_LIMITED,
    ),
    (
        "Sign in to confirm you're not a bot. Use --cookies",
        FailureClass.FORBIDDEN,
        SchedulerOutcome.BOT_CHECK,
    ),
    ("This video is unavailable", FailureClass.NOT_FOUND, SchedulerOutcome.UNAVAILABLE),
    (
        "The uploader has not made this video available in your country (not available in your country)",
        FailureClass.FORBIDDEN,
        SchedulerOutcome.NEUTRAL,
    ),
    ("algo que yt-dlp nunca ha dicho", FailureClass.UPSTREAM_CHANGED, SchedulerOutcome.NEUTRAL),
]


@pytest.mark.parametrize(("message", "failure_class", "outcome"), _TEXTOS_DE_LA_TABLA)
def test_cada_texto_de_la_tabla_da_su_clase_y_su_senal(
    message: str, failure_class: FailureClass, outcome: SchedulerOutcome
) -> None:
    classified = _classify_stderr(f"ERROR: [youtube] {_VIDEO_ID}: {message}", _VIDEO_ID)
    assert classified.failure_class is failure_class
    assert classified.scheduler_outcome is outcome


def test_bot_check_y_rate_limited_comparten_clase_solo_si_la_comparten_y_se_distinguen_por_senal() -> None:
    bot = _classify_stderr(_STDERR_ANTIBOT_PERSISTENTE, _VIDEO_ID)
    assert bot.scheduler_outcome is SchedulerOutcome.BOT_CHECK
    # El caso combinado (bot + 403 en el mismo stderr) manda el bloqueo, no el 403.
    both = _classify_stderr(_STDERR_ANTIBOT_PERSISTENTE_CON_403, _VIDEO_ID)
    assert both.scheduler_outcome is SchedulerOutcome.BOT_CHECK


def test_el_403_medido_en_vivo_sin_ancla_de_id_cuenta() -> None:
    classified = _classify_stderr(_STDERR_403_ANTIBOT, _VIDEO_ID)
    assert classified.scheduler_outcome is SchedulerOutcome.RATE_LIMITED


@pytest.mark.parametrize(("message", "failure_class", "outcome"), _TEXTOS_DE_LA_TABLA[:7])
def test_el_mismo_texto_en_una_linea_que_no_es_error_no_cuenta(
    message: str, failure_class: FailureClass, outcome: SchedulerOutcome
) -> None:
    for prefix in ("WARNING: [youtube] ", "[youtube] ", "  ", "title: ", "description: "):
        classified = _classify_stderr(f"{prefix}{_VIDEO_ID}: {message}", _VIDEO_ID)
        assert classified.failure_class is FailureClass.UPSTREAM_CHANGED
        assert classified.scheduler_outcome is SchedulerOutcome.NEUTRAL


def test_http_429_dentro_de_la_descripcion_no_cuenta() -> None:
    stderr = (
        "Descripcion del video: si ves HTTP Error 429: Too Many Requests, espera\n"
        "WARNING: [youtube] HTTP Error 429: Too Many Requests\n"
        f"ERROR: [youtube] {_VIDEO_ID}: algo que yt-dlp nunca ha dicho"
    )
    classified = _classify_stderr(stderr, _VIDEO_ID)
    assert classified.failure_class is FailureClass.UPSTREAM_CHANGED
    assert classified.scheduler_outcome is SchedulerOutcome.NEUTRAL


def test_una_linea_error_de_otro_id_no_cuenta() -> None:
    stderr = f"ERROR: [youtube] otroVideo123: Sign in to confirm you're not a bot\nERROR: [youtube] {_VIDEO_ID}: raro"
    classified = _classify_stderr(stderr, _VIDEO_ID)
    assert classified.scheduler_outcome is SchedulerOutcome.NEUTRAL
    assert classified.failure_class is FailureClass.UPSTREAM_CHANGED


async def test_acquire_lleva_la_senal_del_clasificador_en_el_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _FakeProcess(
        stdout_lines=[], stderr_data=_STDERR_ANTIBOT_PERSISTENTE.encode("utf-8"), returncode=1
    )
    _patch_subprocess(monkeypatch, process)
    source = YouTubeMusicAudioSource(binary_path=Path("/fake/yt-dlp"))

    with pytest.raises(AudioSourceError) as excinfo:
        await source.acquire(AcquisitionRequest(video_id=_VIDEO_ID, destination_dir=tmp_path))
    assert excinfo.value.failure_class is FailureClass.FORBIDDEN
    assert excinfo.value.scheduler_outcome is SchedulerOutcome.BOT_CHECK
