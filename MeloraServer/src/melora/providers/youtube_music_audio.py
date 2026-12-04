"""Adaptador de yt-dlp: el único sitio donde se sabe que esa herramienta existe.

ADR-0002 §2.1/§5 y `docs/specifications/m13-download.md` §4. Traduce la
invocación de yt-dlp como subproceso a los tipos de `audio_source.py`. Fuera
de este módulo, Melora no sabe que yt-dlp existe.

**Subproceso, nunca la API de Python en proceso** (ADR-0010 §3.5 y §4.2): el
binario vive en un entorno virtual propio y aislado, y nunca se importa. Eso
es lo que permite que la cadena de adquisición se actualice en caliente
(M24b) sin reiniciar el proceso `worker`, y es lo que hace que la batería de
pruebas de este módulo corra sin yt-dlp instalado: lo que se prueba es el
parseo de texto, nunca una ejecución real.

**Lo que no se copia de Downtify, a propósito** (m13-download.md §4.3):
`nocheckcertificate` (debilita TLS, D-48 y `.claude/rules/security.md` lo
prohíben) y `remote_components: ['ejs:github']` (ADR-0010 §4.3 lo prohíbe por
defecto). Tampoco se adopta su orden de `player_client`: medido el
2026-10-10, con ese orden `bestaudio` no tiene ningún formato sólo-audio para
ofrecer y solo `bestaudio/best` "funciona" bajando un `.mp4` con un stream de
vídeo pegado -- exactamente lo que `-f bestaudio` a secas evita, al precio de
fallar limpio (`AudioSourceError`, clasificado) en vez de bajar vídeo en
silencio.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from melora.acquisition.models import FailureClass, SchedulerOutcome
from melora.acquisition.settings import PreferredSourceFormat
from melora.acquisition.ytdlp_toolchain import (
    CURRENT_LINK_NAME,
    IMAGE_BINARY_PATH,
    TOOLCHAIN_ROOT,
    valid_current_dir,
)
from melora.platform.subprocess_env import minimal_subprocess_env
from melora.providers.audio_source import (
    AcquiredAudio,
    AcquisitionProgress,
    AcquisitionRequest,
    AudioSourceCapabilities,
    AudioSourceError,
    OnProgress,
    ProbeResult,
)

#: La imagen del worker trae esta versión, fijada por hash (ADR-0010 §4.2
#: punto 1). Es el binario de respaldo cuando no hay ninguna alternativa
#: instalada.
_IMAGE_BINARY_PATH = IMAGE_BINARY_PATH

#: Deno se queda siempre en la imagen (ADR-0010 §4.2, D-160): el actualizador
#: instala yt-dlp pero no Deno, así que, sea cual sea el binario de yt-dlp
#: resuelto (`current` incluido), el runtime de JavaScript es este.
_IMAGE_DENO_PATH = Path("/opt/toolchain/ytdlp/bin/deno")

#: Interruptor del actualizador (ADR-0010 §4.2). Apagado, `current` se ignora
#: y solo cuenta el binario fijado de la imagen. Se lee en cada resolución,
#: igual que `current`, para que cambiarlo no exija reiniciar el worker.
AUTO_UPDATE_ENV = "MELORA_YTDLP_AUTO_UPDATE"
_AUTO_UPDATE_OFF_VALUES = frozenset({"false", "0", "no", "off"})
_AUTO_UPDATE_ON_VALUES = frozenset({"true", "1", "yes", "on", ""})
_UNKNOWN_VALUE_LOG_CHARS = 20

#: ADR-0010 §4.2 punto 2: un administrador puede instalar una versión
#: alternativa en `/data/toolchain/ytdlp/<versión>/` y hacer que `current`
#: apunte a ella. El cambio en caliente con prueba de humo y reversión es
#: M24b, no este módulo -- aquí solo se **lee** el resultado de esa
#: conmutación, cada vez que hace falta el binario, nunca una sola vez al
#: construir el adaptador: cachear la ruta serviría una versión vieja hasta
#: reiniciar el worker.
_TOOLCHAIN_ROOT = TOOLCHAIN_ROOT
_invalid_current_warned = False
_unknown_switch_value_warned = False

#: Medido 2026-10-10 contra la imagen del worker (m13-download.md §4.4):
#: produce líneas `PROG|status|downloaded_bytes|total_bytes|total_bytes_estimate|speed|eta`.
_PROGRESS_TEMPLATE = (
    "PROG|%(progress.status)s|%(progress.downloaded_bytes)s|"
    "%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|"
    "%(progress.speed)s|%(progress.eta)s"
)
_PROGRESS_LINE_PREFIX = "PROG|"
_PROGRESS_FIELD_COUNT = 7  # "PROG" + 6 campos

#: `--print "after_move:..."` se ejecuta tras mover el fichero a su destino
#: final, así que la ruta que da ya es la definitiva -- evita el `glob` del
#: basename que usa Downtify y que su propio comentario reconoce como frágil.
_FINAL_PRINT_TEMPLATE = "after_move:FINAL|%(filepath)s"
_FINAL_LINE_PREFIX = "FINAL|"

#: Qué stream eligió de verdad yt-dlp. Hace falta porque el selector de abajo
#: lleva un respaldo: sin preguntar qué se bajó, no hay forma de saber si la
#: preferencia se cumplió o se cayó al respaldo.
_CODEC_PRINT_TEMPLATE = "after_move:CODEC|%(acodec)s|%(ext)s"
_CODEC_LINE_PREFIX = "CODEC|"

logger = logging.getLogger(__name__)

#: `acquisition.preferred_source_format` -> selector `-f` de yt-dlp
#: (ADR-0008 §4.4). Todos terminan en `bestaudio` y **ninguno en `/best`**:
#: ese respaldo baja un `.mp4` con vídeo pegado (docstring del módulo y
#: m13-download.md §4.1). El respaldo `bestaudio` es el "como hoy": si la
#: fuente no ofrece lo preferido, se baja lo mejor que haya y `acquire` lo
#: avisa; no se falla el trabajo ("canciones que no se pueden tener" está
#: descartado por el owner). Convertir ese caso a AAC es D-70bis, pendiente.
#:
#: **`aac` filtra por `acodec=mp4a.40.2` (AAC-LC), no sólo por `ext=m4a`**: el
#: formato `139` también es M4A pero es HE-AAC (`mp4a.40.5`) a 49 kbps. Con
#: sólo `ext=m4a` el `139` ganaba cuando faltaba el `140`; medido contra
#: yt-dlp 2026.08.19 con listas de formatos sintéticas. Entre los candidatos
#: que pasan el filtro, la ordenación por defecto de yt-dlp se queda con el
#: de mayor bitrate, así que no se fija un `itag` a dedo (`-f 140` se rompe
#: en cuanto la fuente renumera o ofrece uno mejor).
_FORMAT_SELECTORS: dict[PreferredSourceFormat, str] = {
    PreferredSourceFormat.AUTO: "bestaudio",
    PreferredSourceFormat.OPUS: "bestaudio[acodec=opus]/bestaudio",
    PreferredSourceFormat.AAC: "bestaudio[ext=m4a][acodec=mp4a.40.2]/bestaudio",
}

_AAC_LC_CODEC = "mp4a.40.2"
_AAC_LC_CONTAINER = "m4a"
_OPUS_CODEC = "opus"

#: `NA` es el literal que yt-dlp escribe cuando no sabe un valor. Convertirlo
#: en `0` sería una barra de progreso que miente (D-37, m13-download.md §4.4).
_NA = "NA"

#: Configuración de robustez, no expresión protegida (D-01): se toman los
#: mismos números que mide Downtify porque son hechos sobre la red, no código.
#: `--no-playlist` evita que una URL que resultara ser de una lista de
#: reproducción se tragara más de una pista por job.
_ROBUSTNESS_FLAGS: tuple[str, ...] = (
    "--retries", "10",
    "--fragment-retries", "10",
    "--extractor-retries", "3",
    "--socket-timeout", "30",
    "--sleep-requests", "1",
    "--no-playlist",
)


def _auto_update_enabled() -> bool:
    raw = os.environ.get(AUTO_UPDATE_ENV, "").strip().lower()
    if raw in _AUTO_UPDATE_OFF_VALUES:
        return False
    global _unknown_switch_value_warned
    if raw not in _AUTO_UPDATE_ON_VALUES and not _unknown_switch_value_warned:
        _unknown_switch_value_warned = True  # una vez por proceso, como `current` inválido
        # Fail-open a propósito (ADR-0010 §4.2), pero un typo en el interruptor
        # no puede pasar callado. No es secreto; se trunca por si acaso.
        logger.warning(
            "%s tiene un valor no reconocido (%r); se trata como encendido",
            AUTO_UPDATE_ENV,
            raw[:_UNKNOWN_VALUE_LOG_CHARS],
        )
    return True


def _resolve_binary_path(override: Path | None) -> Path:
    """`override` es solo para pruebas y para quien construya el adaptador
    con una ruta ya decidida. En producción se deja `None`."""
    if override is not None:
        return override
    if not _auto_update_enabled():
        return _IMAGE_BINARY_PATH
    global _invalid_current_warned
    current_dir = valid_current_dir(_TOOLCHAIN_ROOT)
    if current_dir is not None:
        # La ruta resuelta es la que `valid_current_dir` validó; ejecutar la sin
        # resolver dejaría una ventana entre la validación y el uso.
        return Path(os.path.realpath(current_dir / "bin" / "yt-dlp"))
    link = _TOOLCHAIN_ROOT / CURRENT_LINK_NAME
    if (link.is_symlink() or link.exists()) and not _invalid_current_warned:
        # Una vez por proceso: se resuelve en cada job y no debe inundar el log.
        _invalid_current_warned = True
        logger.warning(
            "toolchain `current` no es válido (destino, versión, .ready o "
            "bin/yt-dlp); se usa el yt-dlp de la imagen"
        )
    return _IMAGE_BINARY_PATH


def _js_runtime_flags() -> tuple[str, ...]:
    """Le dice a yt-dlp dónde está Deno: siempre el de la imagen, aunque el
    yt-dlp resuelto sea el de `current`. El subproceso lleva un `PATH` mínimo,
    así que sin esto yt-dlp reporta `JS runtimes: none` y no puede resolver
    los challenges de YouTube. Los scripts del solucionador (`yt-dlp-ejs`) van
    instalados con yt-dlp; no se habilita ningún componente remoto
    (ADR-0010 §4.3)."""
    return ("--js-runtimes", f"deno:{_IMAGE_DENO_PATH}")


#: L-2 de la auditoría: un fichero de configuración plantado (`yt-dlp.conf`)
#: podría activar componentes remotos. Se ignora toda configuración y se
#: prohíben los componentes remotos explícitamente.
_HARDENING_FLAGS: tuple[str, ...] = ("--ignore-config", "--no-remote-components")

#: El `HOME` del usuario de la aplicación es `/app`, que es de root y no se
#: puede escribir: sin esto yt-dlp no guarda su caché y repite en cada descarga
#: la resolución de los *challenges*. `/data/cache` es escribible por el worker.
_YTDLP_CACHE_DIR = Path("/data/cache/yt-dlp")


def _watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _parse_na_int(value: str) -> int | None:
    if value == _NA:
        return None
    try:
        return int(value)
    except ValueError:
        # Un token que no es ni "NA" ni un entero es una forma que no se
        # reconoce: se trata como ausencia -- igual que `NA` -- en vez de
        # abortar toda la adquisición por un solo punto de progreso raro. El
        # `FINAL|` de cierre no depende de que esto se parsee bien.
        return None


def _parse_na_float(value: str) -> float | None:
    if value == _NA:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_progress_line(line: str) -> AcquisitionProgress | None:
    """`None` si la línea no es una línea `PROG|...` -- se ignora, no se lanza:
    yt-dlp mezcla sus propias líneas informativas con las plantillas que se le
    pidieron, y no todas interesan."""
    if not line.startswith(_PROGRESS_LINE_PREFIX):
        return None
    fields = line.split("|")
    if len(fields) != _PROGRESS_FIELD_COUNT:
        return None
    _, _status, downloaded, total, total_estimate, speed, eta = fields
    total_bytes = _parse_na_int(total)
    if total_bytes is None:
        # `total_bytes` solo se conoce con certeza en descargas no
        # fragmentadas; `total_bytes_estimate` es lo que hay mientras tanto.
        total_bytes = _parse_na_int(total_estimate)
    return AcquisitionProgress(
        downloaded_bytes=_parse_na_int(downloaded),
        total_bytes=total_bytes,
        speed_bps=_parse_na_float(speed),
        eta_s=_parse_na_int(eta),
    )


def _parse_final_line(line: str) -> Path | None:
    if not line.startswith(_FINAL_LINE_PREFIX):
        return None
    raw_path = line[len(_FINAL_LINE_PREFIX) :]
    return Path(raw_path) if raw_path else None


def _parse_codec_line(line: str) -> tuple[str, str] | None:
    """`(acodec, ext)` de una línea `CODEC|...`, o `None` si no lo es."""
    if not line.startswith(_CODEC_LINE_PREFIX):
        return None
    fields = line.split("|")
    if len(fields) != 3:
        return None
    _, audio_codec, container = fields
    return audio_codec, container


def _preference_was_honored(
    preferred: PreferredSourceFormat, audio_codec: str, container: str
) -> bool:
    if preferred is PreferredSourceFormat.AAC:
        return audio_codec == _AAC_LC_CODEC and container == _AAC_LC_CONTAINER
    if preferred is PreferredSourceFormat.OPUS:
        return audio_codec == _OPUS_CODEC
    return True


def _first_error_line(stderr_text: str) -> str:
    """El mensaje más útil de un `stderr` de yt-dlp: su línea `ERROR:`, que es
    donde vive la clase del fallo (m13-download.md §4.5). Si no hay ninguna
    -- no debería pasar con exit != 0, pero yt-dlp no lo garantiza --, la
    última línea no vacía es mejor que nada."""
    for line in stderr_text.splitlines():
        if line.startswith("ERROR:"):
            return line
    stripped = stderr_text.strip()
    if stripped:
        return stripped.splitlines()[-1]
    return "(yt-dlp no escribió nada en stderr)"


#: 429 es el límite de peticiones; 403 y 402 los usa YouTube para lo mismo
#: (m13-download.md §4.5.1; FAQ de yt-dlp para el 402).
_RATE_LIMIT_HTTP_CODES = ("429", "403", "402")

#: Una línea de error de un extractor con id: `ERROR: [youtube] <id>: <mensaje>`.
#: Sólo sirve para descartar las que nombran **otro** vídeo (D3-A-H.3). El id no
#: puede llevar espacios ni `:`, así que `ERROR: [youtube] HTTP Error 429:` (sin
#: id) no encaja y se trata como una línea `ERROR:` más.
_YOUTUBE_ERROR_LINE = re.compile(r"^ERROR: \[youtube\] (?P<line_video_id>[^\s:]+): ")


@dataclass(frozen=True, slots=True)
class ClassifiedFailure:
    """Lo que el clasificador saca de un `stderr`: la clase del **job** y la
    señal que ese mismo texto manda al freno de instancia (ADR-0028 §4.1).
    Van juntas porque `bot_check` y `rate_limited` no se distinguen por clase
    (`bot_check` conserva `FORBIDDEN`)."""

    failure_class: FailureClass
    scheduler_outcome: SchedulerOutcome


def _error_lines(stderr_text: str, video_id: str | None) -> str:
    """Las líneas de `stderr` que cuentan para clasificar, unidas.

    Sólo las que empiezan por `ERROR:` (D2-7): un `WARNING:` u otra línea puede
    arrastrar texto ajeno al fallo (la descripción del vídeo, p. ej.; el título
    no llega porque la plantilla de salida es `%(id)s.%(ext)s`). Con `video_id`,
    una línea `ERROR: [youtube] <otro id>:` tampoco cuenta (D3-A-H.3). El resto
    de formas de `ERROR:` se admiten porque yt-dlp las emite así de verdad:
    `ERROR: unable to download video data: HTTP Error 403` (medido en vivo) o
    `ERROR: [generic] Unable to download webpage`.
    """
    kept: list[str] = []
    for line in stderr_text.splitlines():
        if not line.startswith("ERROR:"):
            continue
        match = _YOUTUBE_ERROR_LINE.match(line)
        if match and video_id is not None and match["line_video_id"] != video_id:
            continue
        kept.append(line)
    return "\n".join(kept)


def _classify_stderr(stderr_text: str, video_id: str | None = None) -> ClassifiedFailure:
    """Clasifica un fallo de yt-dlp por el texto de `stderr` -- el código de
    salida es `1` para todo y no discrimina nada (medido 2026-10-11,
    m13-download.md §4.5) -- y decide la señal al freno (ADR-0028 §4.1).

    Sólo se mira dentro de las líneas `ERROR:` (`_error_lines`).

    **Cualquier cosa que no coincida con ningún patrón se clasifica
    `UPSTREAM_CHANGED`, nunca `TRANSIENT`**: es la decisión ya tomada de
    ADR-0005 §8 -- un texto que no se reconoce es la señal de que yt-dlp o el
    origen cambiaron, y el lado seguro es fallar fuerte y levantar la alarma
    de salud del proveedor. Su señal al freno es `neutral`.

    **Orden de evaluación, de más específico a más general:**
    1. Identidad del vídeo (`NOT_FOUND`). Sólo «video is unavailable» manda
       `unavailable` (candidata a la racha); un id mal formado o «formato no
       disponible» son `neutral`.
    2. Bloqueo persistente (`FORBIDDEN`): el aviso anti-bot manda `bot_check`
       y el bloqueo geográfico `neutral`. **Va antes que el punto 3 a
       propósito**: el aviso puede venir con un `HTTP Error 403` en el mismo
       `stderr`, y entonces manda el mensaje específico.
    3. `HTTP Error 429/403/402:` y «This content isn't available»
       (`RATE_LIMITED`, señal `rate_limited`). Lo segundo se comprueba antes
       de la caída a `UPSTREAM_CHANGED`. El 403 pasajero se distingue del
       persistente por el contador de intentos, no aquí.
    4. Host inalcanzable (`TRANSIENT`, `neutral`).
    """
    text = _error_lines(stderr_text, video_id)
    if "video is unavailable" in text:
        return ClassifiedFailure(FailureClass.NOT_FOUND, SchedulerOutcome.UNAVAILABLE)
    if "Incomplete YouTube ID" in text or "Requested format is not available" in text:
        return ClassifiedFailure(FailureClass.NOT_FOUND, SchedulerOutcome.NEUTRAL)
    if "Sign in to confirm you're not a bot" in text:
        return ClassifiedFailure(FailureClass.FORBIDDEN, SchedulerOutcome.BOT_CHECK)
    if "not available in your country" in text:
        return ClassifiedFailure(FailureClass.FORBIDDEN, SchedulerOutcome.NEUTRAL)
    if "This content isn't available" in text or any(
        f"HTTP Error {code}" in text for code in _RATE_LIMIT_HTTP_CODES
    ):
        return ClassifiedFailure(FailureClass.RATE_LIMITED, SchedulerOutcome.RATE_LIMITED)
    if "Unable to download webpage" in text or "TransportError" in text:
        return ClassifiedFailure(FailureClass.TRANSIENT, SchedulerOutcome.NEUTRAL)
    return ClassifiedFailure(FailureClass.UPSTREAM_CHANGED, SchedulerOutcome.NEUTRAL)


def _parse_probe_stdout(stdout_text: str) -> ProbeResult:
    lines = [line for line in stdout_text.strip().splitlines() if line]
    if not lines:
        raise AudioSourceError(
            "yt-dlp terminó con éxito pero --simulate --print no imprimió nada",
            failure_class=FailureClass.UPSTREAM_CHANGED,
        )
    parts = lines[-1].split("|")
    if len(parts) != 2:
        raise AudioSourceError(
            f"salida de --simulate con forma inesperada: {lines[-1]!r}",
            failure_class=FailureClass.UPSTREAM_CHANGED,
        )
    _video_id, duration_raw = parts
    return ProbeResult(available=True, duration_s=_parse_na_int(duration_raw))


class YouTubeMusicAudioSource:
    """`AudioSource` v1 (ADR-0002 §2.2, D-02, D-16): yt-dlp como subproceso."""

    capabilities = AudioSourceCapabilities(
        remote_acquisition=True,
        local_scan=False,
        # Ver el docstring de `AcquiredAudio`: la medición con ffprobe es la
        # publicación atómica, un encargo aparte de éste.
        provides_technical_metadata=False,
    )

    def __init__(
        self,
        *,
        binary_path: Path | None = None,
        preferred_source_format: PreferredSourceFormat = PreferredSourceFormat.AAC,
    ) -> None:
        self._binary_path_override = binary_path
        self._preferred_source_format = preferred_source_format

    def _binary_path(self) -> Path:
        return _resolve_binary_path(self._binary_path_override)

    async def probe(self, video_id: str) -> ProbeResult:
        binary_path = self._binary_path()
        argv = [
            str(binary_path),
            *_HARDENING_FLAGS,
            *_js_runtime_flags(),
            "--cache-dir", str(_YTDLP_CACHE_DIR),
            "--simulate",
            "--no-playlist",
            "--print", "%(id)s|%(duration)s",
            _watch_url(video_id),
        ]
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # H-1 (auditoría de seguridad M13), confirmado ejecutando un hijo
            # real y preguntándole qué veía: sin `env=` explícito el hijo
            # hereda `os.environ` completo, incluida
            # `MELORA_DB_WORKER_PASSWORD`. Ver el docstring de
            # `minimal_subprocess_env` para por qué importa en concreto aquí
            # (yt-dlp ejecuta `deno` para resolver *challenges* del origen).
            env=minimal_subprocess_env(),
        )
        stdout_bytes, stderr_bytes = await process.communicate()
        if process.returncode == 0:
            return _parse_probe_stdout(stdout_bytes.decode("utf-8", errors="replace"))

        stderr_text = stderr_bytes.decode("utf-8", errors="replace")
        classified = _classify_stderr(stderr_text, video_id)
        if classified.failure_class is FailureClass.NOT_FOUND:
            # No es que `probe` haya fallado: es la respuesta que vino a
            # buscar. "El vídeo no existe" es disponibilidad, no un error de
            # infraestructura -- igual que `CandidateTrack.available=False`
            # en `catalog.py` es una respuesta legítima y no un fallo.
            return ProbeResult(available=False, duration_s=None)
        raise AudioSourceError(
            f"yt-dlp no pudo comprobar {video_id}: {_first_error_line(stderr_text)}",
            failure_class=classified.failure_class,
            scheduler_outcome=classified.scheduler_outcome,
        )

    async def acquire(
        self, request: AcquisitionRequest, on_progress: OnProgress | None = None
    ) -> AcquiredAudio:
        # El directorio de trabajo es responsabilidad de quien pide la
        # adquisición (ADR-0005), pero yt-dlp necesita que exista antes de
        # escribir en él.
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        output_template = str(request.destination_dir / "%(id)s.%(ext)s")
        binary_path = self._binary_path()
        argv = [
            str(binary_path),
            *_HARDENING_FLAGS,
            *_js_runtime_flags(),
            "--cache-dir", str(_YTDLP_CACHE_DIR),
            # Nunca "/best" al final: m13-download.md §4.1. Ver `_FORMAT_SELECTORS`.
            "-f", _FORMAT_SELECTORS[self._preferred_source_format],
            "--newline",
            "--progress",  # obligatorio: sin esto, yt-dlp no emite nada con stdout no-terminal
            "--progress-template", _PROGRESS_TEMPLATE,
            "--print", _FINAL_PRINT_TEMPLATE,
            "--print", _CODEC_PRINT_TEMPLATE,
            *_ROBUSTNESS_FLAGS,
            "-o", output_template,
            # Hueco preparado para credenciales (D-29, ADR-0010 §4.3 punto 5):
            # si algún día hace falta pasar cookies o un PO token, van por
            # fichero temporal o entrada estándar (p. ej. "--cookies <ruta>"),
            # nunca como argumento de línea de órdenes, porque los argumentos
            # son visibles para cualquier proceso de la máquina. Hoy no hay
            # ninguna credencial configurada, así que no hay flag que añadir.
            "--",
            _watch_url(request.video_id),
        ]
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # H-1: mismo motivo que en `probe` -- ver su comentario y el
            # docstring de `minimal_subprocess_env`.
            env=minimal_subprocess_env(),
        )
        assert process.stdout is not None
        assert process.stderr is not None

        final_path: Path | None = None
        downloaded_stream: tuple[str, str] | None = None

        async def _read_stdout() -> None:
            nonlocal final_path, downloaded_stream
            assert process.stdout is not None
            async for raw_line in process.stdout:
                line = raw_line.decode("utf-8", errors="replace").strip()
                progress = _parse_progress_line(line)
                if progress is not None:
                    if on_progress is not None:
                        on_progress(progress)
                    continue
                final = _parse_final_line(line)
                if final is not None:
                    final_path = final
                    continue
                stream = _parse_codec_line(line)
                if stream is not None:
                    downloaded_stream = stream

        async def _read_stderr() -> bytes:
            assert process.stderr is not None
            return await process.stderr.read()

        try:
            # Las dos tuberías se leen a la vez: si se agotara primero el
            # stdout y se leyera stderr después, un yt-dlp que llenara el
            # búfer de stderr mientras todavía escribe progreso dejaría el
            # subproceso bloqueado para siempre esperando que alguien lo
            # vaciara.
            _, stderr_bytes = await asyncio.gather(_read_stdout(), _read_stderr())
            returncode = await process.wait()
        except asyncio.CancelledError:
            # El plazo global de intento (`worker.py`, m13-download.md §4.6)
            # cancela esta espera cuando yt-dlp no avanza. Dejar de esperar
            # no basta: sin matarlo aquí, el subproceso queda huérfano
            # consumiendo red y CPU -- exactamente lo que ese plazo existe
            # para evitar. Se espera a que `kill()` surta efecto (`wait()`)
            # antes de propagar, para no dejarlo zombi a nivel de sistema
            # operativo tampoco.
            try:
                process.kill()
            except ProcessLookupError:
                # Ya había terminado por su cuenta justo cuando llegó la
                # cancelación -- no hay nada que matar, sólo recoger.
                pass
            await process.wait()
            raise

        if returncode != 0 or final_path is None:
            stderr_text = stderr_bytes.decode("utf-8", errors="replace")
            classified = _classify_stderr(stderr_text, request.video_id)
            raise AudioSourceError(
                f"yt-dlp no pudo adquirir {request.video_id}: "
                f"{_first_error_line(stderr_text)}",
                failure_class=classified.failure_class,
                scheduler_outcome=classified.scheduler_outcome,
            )
        self._warn_if_preference_not_honored(request.video_id, downloaded_stream)
        return AcquiredAudio(file_path=final_path)

    def _warn_if_preference_not_honored(
        self, video_id: str, downloaded_stream: tuple[str, str] | None
    ) -> None:
        """Deja rastro de las pistas que la pool recibió en un formato distinto
        del preferido, para poder encontrarlas cuando exista la conversión
        (D-70bis). La verdad definitiva queda en `audio_asset.codec`/`.container`;
        este aviso es lo que las hace buscables en el log. Se nombra por
        `video_id` porque es lo único de la pista que conoce el adaptador (ver
        `AcquisitionRequest`)."""
        preferred = self._preferred_source_format
        if downloaded_stream is None:
            if preferred is not PreferredSourceFormat.AUTO:
                logger.warning(
                    "video_id=%s: preferred_source_format=%s pero yt-dlp no "
                    "informó qué stream bajó; no se puede comprobar si se cumplió",
                    video_id,
                    preferred.value,
                )
            return
        audio_codec, container = downloaded_stream
        if _preference_was_honored(preferred, audio_codec, container):
            return
        logger.warning(
            "video_id=%s: preferred_source_format=%s no disponible en la fuente; "
            "se descargó el mejor audio (acodec=%s, ext=%s) sin convertir "
            "(conversión pendiente, D-70bis)",
            video_id,
            preferred.value,
            audio_codec,
            container,
        )
