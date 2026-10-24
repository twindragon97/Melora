"""Publicación atómica de un asset de audio ya descargado.

ADR-0004 §3 ("Publicación atómica: descarga en `/data/tmp`, validación,
`rename` al layout definitivo, y solo entonces `state = available`. Un asset
a medias nunca es visible.") y ADR-0005 §9 (persistencia de jobs/workers, que
depende de que un asset visible esté siempre completo). El orden es el punto
entero de este módulo:

    1. medir con `ffprobe` (subproceso, igual que yt-dlp en
       `providers/youtube_music_audio.py`)
    2. validar forma de los streams y duración
    3. calcular el `sha256` del fichero ya descargado
    4. `rename` (`os.replace`, atómico) al layout direccionado por contenido
    5. **solo entonces** `INSERT audio_asset (state='available')` y enlazar
       `track_asset`

**El paso 4, medido el 2026-10-12 ejecutando una descarga real dentro del
contenedor, no es un simple `os.replace`.** `docker-compose.yml` monta
`media`, `cache` e `instance` en volúmenes, y deliberadamente **no** monta
nada en `/data/tmp` (ADR-0004 §8.1 lo excluye del backup a propósito). Eso
deja los temporales del worker en la capa del contenedor (overlay) y el
destino en otro dispositivo (el volumen de medios), y `rename(2)` nunca
cruza dispositivos: `os.replace` falla con `OSError(errno.EXDEV)`
("Invalid cross-device link"). Por eso `_publish_bytes_to_destination`
intenta primero el `rename` directo (el camino rápido, correcto cuando
ambas rutas comparten dispositivo) y solo si eso falla con `EXDEV` cae a
copiar+fsync+renombrar dentro del propio volumen de medios -- ver su
docstring para el detalle. Esto se documenta aquí explícitamente para que
nadie lo quite por parecer redundante con un `os.replace` que, en las
pruebas (que usan la misma raíz para origen y destino), nunca falla.

**El paso 4 antes que el 5 no es un detalle de implementación: es la
garantía.** Si una fila `audio_asset.state = 'available'` pudiera existir
antes de que el fichero estuviera en su ruta final, cualquier lector de la
pool (compartida entre usuarios, D-03) podría anunciar un asset reproducible
cuyo fichero todavía no está donde la fila dice que está -- un asset "a
medias" visible, que es exactamente lo que la publicación atómica prohíbe.
Este módulo nunca escribe la fila antes de que el `rename` haya terminado.

Este módulo **no** es el bucle del worker: no reclama jobs, no hace
`heartbeat`, no decide reintentos. Recibe un fichero ya descargado en
`/data/tmp/jobs/<job_id>/...` y una conexión ya abierta (la transacción es
responsabilidad de quien llama, igual que en `matching/store.py`), y hace
exactamente la publicación. El worker que orquesta jobs es un encargo aparte.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.models import FailureClass
from melora.matching.settings import DurationThresholds
from melora.platform.errors import DatabaseUnavailableError, MeloraError
from melora.platform.subprocess_env import minimal_subprocess_env

#: Reutiliza el mismo criterio que M11 aplica a los candidatos de matching
#: (`matching/scoring.py::_duration_filter`), no se inventa un umbral nuevo
#: para la publicación: `DurationThresholds.tolerated_s` es la misma
#: hipótesis de partida (fades, silencios finales, radio edits) y vive en un
#: solo sitio ajustable (`matching/settings.py`).
_DEFAULT_DURATION_TOLERANCE_MS = DurationThresholds().tolerated_s * 1000

#: A diferencia de yt-dlp (ADR-0010 §4.2: toolchain propio, con hot-swap en
#: `/data/toolchain/ytdlp/current` porque el extractor se desactualiza con
#: YouTube), `ffprobe` no tiene esa historia: es una utilidad de FFmpeg que
#: viaja empaquetada en la imagen del worker como cualquier otro binario de
#: sistema. Un nombre resuelto por `PATH` es suficiente; no hay versión que
#: conmutar en caliente.
_DEFAULT_FFPROBE_BINARY = Path("ffprobe")

#: ADR-0004 §3: `/data/media/audio/<sha256[0:2]>/<sha256[2:4]>/<sha256>.<ext>`.
_DEFAULT_MEDIA_AUDIO_ROOT = Path("/data/media/audio")

_HASH_CHUNK_BYTES = 1024 * 1024

#: Plazo de cada invocación de `ffprobe`. Medir un fichero local tarda
#: milisegundos; 60 s solo corta un proceso colgado.
_FFPROBE_TIMEOUT_SECONDS = 60.0


class AudioValidationError(MeloraError):
    """ADR-0005 §8, fila "Validación fallida": duración fuera de tolerancia,
    codec imposible o fichero corrupto. Siempre `FailureClass.VALIDATION`: el
    ADR trata esas tres causas como una sola clase a efectos de reintento
    (limitado, con otro candidato de fuente si lo hay).
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.failure_class = FailureClass.VALIDATION


#: Firma de "quien ejecuta un ffprobe": recibe el argv completo y devuelve
#: `(returncode, stdout, stderr)`. Existe para que las pruebas unitarias
#: puedan sustituir el subproceso real por un doble -- `ffprobe` no está
#: instalado en este host (solo en la imagen del worker), así que una prueba
#: que dependiera del binario real no podría correr aquí nunca.
FfprobeRunner = Callable[[Sequence[str]], Awaitable[tuple[int, bytes, bytes]]]


async def _default_ffprobe_runner(argv: Sequence[str]) -> tuple[int, bytes, bytes]:
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # H-1 (auditoría de seguridad M13), confirmado ejecutando un hijo real
        # y preguntándole qué veía: sin `env=` explícito el hijo hereda
        # `os.environ` completo, incluida `MELORA_DB_WORKER_PASSWORD`. Ver el
        # docstring de `minimal_subprocess_env` (mismo helper que
        # `providers/youtube_music_audio.py`, para que las tres llamadas no
        # diverjan).
        env=minimal_subprocess_env(),
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(), timeout=_FFPROBE_TIMEOUT_SECONDS
        )
    except (asyncio.CancelledError, TimeoutError) as exc:
        # Desde F13 la publicación no se cancela por lease perdida, así que un
        # ffprobe colgado retendría el slot para siempre sin este plazo. Igual
        # que `youtube_music_audio.py`: matar y recoger antes de salir, para no
        # dejar un huérfano ni un zombi.
        try:
            process.kill()
        except ProcessLookupError:
            pass  # terminó justo ahora: solo queda recogerlo
        await process.wait()
        if isinstance(exc, TimeoutError):
            raise AudioValidationError(
                f"ffprobe no terminó en {_FFPROBE_TIMEOUT_SECONDS:g} s"
            ) from exc
        raise
    return process.returncode, stdout_bytes, stderr_bytes


def _video_stream_count_argv(binary: Path, file: Path) -> list[str]:
    return [
        str(binary),
        "-v", "error",
        "-select_streams", "v",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        str(file),
    ]


def _audio_stream_count_argv(binary: Path, file: Path) -> list[str]:
    return [
        str(binary),
        "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        str(file),
    ]


def _metadata_argv(binary: Path, file: Path) -> list[str]:
    # Solo se pide `bit_rate` de `format`, nunca de `stream`: medido que
    # ffprobe da `stream.bit_rate = N/A` para Opus en WebM, así que pedirlo
    # ahí sería un campo que nunca se puede usar. `-of json` en vez del
    # formato `key=value` por defecto: una lista separada por comas dentro de
    # un valor (`format_name`) es ambigua con un parser de líneas hecho a
    # mano, y JSON ya la trae como una sola cadena sin que haga falta
    # adivinar dónde empieza el siguiente campo.
    return [
        str(binary),
        "-v", "error",
        "-select_streams", "a:0",
        "-show_entries",
        "stream=codec_name,sample_rate,channels:format=format_name,duration,bit_rate",
        "-of", "json",
        str(file),
    ]


def _count_stream_lines(stdout_text: str) -> int:
    return len([line for line in stdout_text.splitlines() if line.strip()])


async def _run_text(runner: FfprobeRunner, argv: Sequence[str]) -> str:
    returncode, stdout_bytes, stderr_bytes = await runner(argv)
    if returncode != 0:
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise AudioValidationError(
            f"ffprobe terminó con código {returncode}: "
            f"{stderr_text or '(sin stderr)'}"
        )
    return stdout_bytes.decode("utf-8", errors="replace")


@dataclass(frozen=True, slots=True)
class _ProbedAudio:
    """Lo que `probe_audio` midió, ya validado en forma (un solo stream de
    audio, ninguno de vídeo) pero todavía no contrastado contra la duración
    esperada de la pista -- eso lo hace `_validate_duration`, aparte, porque
    necesita un dato (`expected_duration_ms`) que `probe_audio` no tiene.
    """

    codec: str
    sample_rate_hz: int
    channels: int
    bitrate_bps: int
    duration_ms_measured: int
    #: Crudo, tal cual lo da ffprobe (p. ej. `"matroska,webm"`). Se conserva
    #: para depuración, pero `_derive_container` deliberadamente no lo usa
    #: para decidir el `container` que se persiste -- ver su docstring.
    format_name_raw: str


def _parse_metadata(stdout_text: str) -> _ProbedAudio:
    try:
        payload = json.loads(stdout_text)
    except json.JSONDecodeError as exc:
        raise AudioValidationError(
            f"ffprobe no devolvió JSON válido para los metadatos: {exc}"
        ) from exc

    streams = payload.get("streams") or []
    if not streams:
        # No debería poder pasar si la validación de forma ya contó un
        # stream de audio, pero un ffprobe que cambiara de comportamiento
        # entre invocaciones es justo el caso que esta comprobación cierra en
        # vez de asumir.
        raise AudioValidationError(
            "ffprobe no describió ningún stream de audio al pedir metadatos."
        )
    stream = streams[0]
    fmt = payload.get("format") or {}

    try:
        codec = str(stream["codec_name"])
        sample_rate_hz = int(stream["sample_rate"])
        channels = int(stream["channels"])
        bitrate_bps = int(float(fmt["bit_rate"]))
        duration_ms_measured = round(float(fmt["duration"]) * 1000)
        format_name_raw = str(fmt["format_name"])
    except (KeyError, TypeError, ValueError) as exc:
        # Un dato ausente o no numérico (el literal `"N/A"` incluido) es
        # exactamente "codec imposible" / "fichero corrupto" de la tabla de
        # ADR-0005 §8: no se inventa un valor, se rechaza la publicación.
        raise AudioValidationError(
            f"ffprobe devolvió metadatos incompletos o no numéricos: {exc}"
        ) from exc

    return _ProbedAudio(
        codec=codec,
        sample_rate_hz=sample_rate_hz,
        channels=channels,
        bitrate_bps=bitrate_bps,
        duration_ms_measured=duration_ms_measured,
        format_name_raw=format_name_raw,
    )


def _validate_stream_shape(*, video_stream_count: int, audio_stream_count: int) -> None:
    """Exactamente un stream de audio y ninguno de vídeo.

    No es cortesía: es lo que hace honesto `format.bit_rate`. Medido (M13):
    un `.mp4` con un stream de vídeo pegado reporta `format.bit_rate =
    106 379`, un número verosímil que no es el bitrate del audio y que nadie
    notaría como roto -- un dato falso que parece bueno es peor que un fallo
    (D-37). Por eso esta comprobación va **antes** de confiar en ningún
    número del formato.
    """
    if video_stream_count > 0:
        raise AudioValidationError(
            f"el fichero lleva {video_stream_count} stream(s) de vídeo; "
            "el bitrate de formato no sería el del audio."
        )
    if audio_stream_count != 1:
        raise AudioValidationError(
            "se esperaba exactamente 1 stream de audio; ffprobe reporta "
            f"{audio_stream_count}."
        )


def _validate_duration(*, measured_ms: int, expected_ms: int, tolerance_ms: int) -> None:
    """ADR-0005 §8, última fila: "el audio obtenido no corresponde a la
    pista". El criterio y el número son los de `matching/scoring.py`
    (`DurationThresholds.tolerated_s`), no un umbral nuevo.
    """
    delta_ms = abs(measured_ms - expected_ms)
    if delta_ms > tolerance_ms:
        raise AudioValidationError(
            "la duración medida no corresponde a la pista: "
            f"Δ={delta_ms} ms > tolerancia {tolerance_ms} ms "
            f"(medido {measured_ms} ms, esperado {expected_ms} ms)."
        )


async def probe_audio(
    downloaded_file: Path,
    *,
    ffprobe_binary: Path = _DEFAULT_FFPROBE_BINARY,
    run_ffprobe: FfprobeRunner | None = None,
) -> _ProbedAudio:
    """Pasos 1 y 2: mide con `ffprobe` y valida la forma de los streams.

    Tres invocaciones como máximo, y las dos primeras cortan la tercera si
    fallan: pedir metadatos de un fichero cuya forma ya se sabe inválida
    sería un subproceso de más por un resultado que de todos modos se va a
    descartar.
    """
    runner = run_ffprobe or _default_ffprobe_runner

    video_stream_count = _count_stream_lines(
        await _run_text(runner, _video_stream_count_argv(ffprobe_binary, downloaded_file))
    )
    audio_stream_count = _count_stream_lines(
        await _run_text(runner, _audio_stream_count_argv(ffprobe_binary, downloaded_file))
    )
    _validate_stream_shape(
        video_stream_count=video_stream_count, audio_stream_count=audio_stream_count
    )

    metadata_text = await _run_text(
        runner, _metadata_argv(ffprobe_binary, downloaded_file)
    )
    return _parse_metadata(metadata_text)


def _derive_container(downloaded_file: Path) -> str:
    """`ffprobe` da `format_name` como una lista de alias del demuxer (p. ej.
    `"matroska,webm"` para WebM, o `"mov,mp4,m4a,3gp,3g2,mj2"` para MP4):
    son los nombres internos que el propio FFmpeg tiene grabados para ese
    demuxer, en un orden fijo que no es "genérico primero, específico
    después" -- partirla por la coma y quedarse con un índice fijo daría
    `"mj2"` para un MP4 corriente, que es simplemente falso.

    Lo que sí es un hecho, no una lectura ambigua de una lista interna, es la
    extensión con la que yt-dlp ya nombró el fichero descargado: la decidió
    el propio proceso de adquisición al elegir el contenedor real. Se usa
    esa, en minúsculas y sin el punto.
    """
    suffix = downloaded_file.suffix.lower().lstrip(".")
    if not suffix:
        raise ValueError(
            f"{downloaded_file} no tiene extensión; no se puede derivar el "
            "container publicado."
        )
    return suffix


def _destination_path(media_root: Path, content_sha256: str, container: str) -> Path:
    """ADR-0004 §3: `<sha256[0:2]>/<sha256[2:4]>/<sha256>.<ext>`.

    La ruta no identifica la pista (ADR-0004 §3): solo depende del hash del
    fichero publicado y del container, nunca de `track_id` ni de
    `variant_key`.
    """
    return media_root / content_sha256[0:2] / content_sha256[2:4] / f"{content_sha256}.{container}"


def _storage_ref(content_sha256: str, container: str) -> str:
    """Relativo a `/data/media`, nunca absoluto: ADR-0004 §3 permite montar
    los directorios de medios en un volumen distinto, y una ruta absoluta
    ataría `storage_ref` al punto de montaje de hoy.
    """
    return f"audio/{content_sha256[0:2]}/{content_sha256[2:4]}/{content_sha256}.{container}"


def _sha256_of_file(path: Path) -> str:
    """Sobre el fichero **publicado** (ADR-0004 §3). En M13 no hay remux de
    ingesta, así que son los mismos bytes que se descargaron -- se dice aquí
    explícitamente para que nadie, el día que llegue el remux, asuma que esta
    función ya lo tiene en cuenta: ese día el hash se calculará sobre el
    resultado del remux, no sobre el fichero que entra a esta función, y esta
    misma función seguirá siendo correcta porque recibe ya la ruta final a
    hashear, sea cual sea su origen.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class PublishedAudioAsset:
    """El resultado de `publish_audio`: el asset con el que `track_id` queda
    enlazado, y si fue éste el que lo creó o si reutilizó uno existente
    (D-69, deduplicación de bytes).
    """

    asset_id: uuid.UUID
    track_id: uuid.UUID
    content_sha256: str
    storage_ref: str
    #: El tamaño del fichero **ya publicado** (medido antes del `rename`,
    #: sobre el mismo fichero que luego aterriza en `destination`). Quien
    #: llama no puede volver a medirlo del disco después de esta llamada: el
    #: `os.replace` de arriba ya movió el fichero de su ruta de origen, así
    #: que ese valor es la única fuente fiable (`worker.py::_finish_success`
    #: lo usa en vez de volver a hacer `stat()` sobre una ruta que ya no
    #: existe).
    byte_size: int
    #: `True` cuando otra publicación concurrente o previa ya tenía estos
    #: mismos bytes: esta llamada no creó la fila de `audio_asset`, solo
    #: enlazó `track_asset` a la que ya existía.
    reused_existing_asset: bool


#: Paso 5: la fila nace ya `state='available'`, nunca `downloading` seguida
#: de un `UPDATE` -- para entonces el fichero ya está en su ruta final (paso
#: 4, siempre antes que esta sentencia). `ON CONFLICT (content_sha256) DO
#: NOTHING` es la mitad de la deduplicación de bytes (D-69): si otra
#: publicación concurrente ganó la carrera con el mismo hash, esta sentencia
#: no falla ni duplica, simplemente no inserta nada y `RETURNING` no da fila.
_INSERT_AUDIO_ASSET_SQL = text(
    "INSERT INTO audio_asset "
    "(id, content_sha256, storage_ref, byte_size, container, codec, "
    " bitrate_bps, sample_rate_hz, channels, duration_ms_measured, "
    " source_kind, source_ref, acquired_at, acquired_by_source_id, state) "
    "VALUES (:id, :content_sha256, :storage_ref, :byte_size, :container, "
    " :codec, :bitrate_bps, :sample_rate_hz, :channels, "
    " :duration_ms_measured, :source_kind, :source_ref, :acquired_at, "
    " :acquired_by_source_id, 'available') "
    "ON CONFLICT (content_sha256) DO NOTHING "
    "RETURNING id"
)

_SELECT_ASSET_ID_BY_HASH_SQL = text(
    "SELECT id FROM audio_asset WHERE content_sha256 = :content_sha256"
)

#: `ON CONFLICT` contra la propia clave primaria `(track_id, asset_id)`:
#: repetir el enlace no es un error, es la misma publicación observada dos
#: veces (idempotencia, igual que el resto de la adquisición).
_INSERT_TRACK_ASSET_SQL = text(
    "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
    "VALUES (:track_id, :asset_id, :is_primary, 'auto', :bound_at) "
    "ON CONFLICT (track_id, asset_id) DO NOTHING"
)


def _fsync_directory(directory: Path) -> None:
    """Fuerza a disco la entrada de directorio del `rename`, no solo los
    bytes del fichero.

    Un `fsync` del fichero (en `_publish_bytes_to_destination`) garantiza que
    los datos están en disco; no garantiza que el `rename` que lo cuelga del
    directorio de destino sobreviva a un corte de corriente justo después --
    esa entrada vive en el directorio contenedor, no en el fichero, y es el
    "fsync gotcha" conocido de POSIX. Por eso se sincroniza también el
    directorio tras el `rename` dentro del volumen de medios.

    Solo tiene sentido donde se puede abrir un directorio como descriptor de
    fichero (Linux, que es donde vive `/data/media` en producción); en
    Windows -- donde corren las pruebas unitarias -- esa operación no existe
    y lanzaría, así que un fallo aquí se ignora: no hay nada que forzar y no
    es motivo para que la publicación entera falle.
    """
    try:
        directory_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    except OSError:
        pass
    finally:
        os.close(directory_fd)


def _publish_bytes_to_destination(source: Path, destination: Path) -> None:
    """Paso 4: mueve `source` a `destination`, atómico en el destino incluso
    cuando origen y destino están en sistemas de ficheros distintos.

    **Encontrado el 2026-10-12 ejecutando una descarga real dentro del
    contenedor, no leyendo código:** `/data/tmp` vive en la capa overlay del
    contenedor y `/data/media` en un volumen aparte (`docker-compose.yml` no
    monta nada en `/data/tmp`, y ADR-0004 §8.1 lo excluye del backup a
    propósito), así que el `os.replace` directo entre ambos falla con
    `OSError(errno.EXDEV)` -- `rename(2)` nunca cruza dispositivos. Es el
    motivo de que exista este fallback: sin él, la publicación atómica
    descrita en el docstring del módulo está rota en producción tal como se
    despliega hoy, aunque toda prueba que comparta una sola raíz de
    temporales y medios (como `tmp_path` en las unitarias) no pueda verlo.

    El camino rápido (`os.replace` directo) se intenta siempre primero: es
    el correcto y el barato cuando ambas rutas sí comparten dispositivo, y
    no hay que pagar una copia completa del fichero cuando no hace falta.
    Solo si eso falla con `EXDEV` se cae al fallback, que:

    1. Copia a un nombre temporal **dentro del directorio de destino**
       (mismo dispositivo que `destination`, así que el `rename` final de
       este mismo fallback sí es atómico) -- nunca se escribe directamente
       sobre `destination`, para que un lector de la pool jamás vea una
       ruta final a medio escribir.
    2. Fuerza esos bytes a disco (`fsync` del fichero) antes de renombrar:
       un `rename` atómico sobre bytes que solo existen en caché no protege
       de un corte de corriente.
    3. Renombra dentro del volumen de medios (`os.replace`, ahora sí mismo
       dispositivo) y sincroniza el directorio de destino.

    Si la copia revienta a mitad, se borra el `.part-*` antes de propagar el
    error: un temporal huérfano dentro del volumen de medios sería peor que
    el fallo original, porque nadie sabría de dónde salió.
    """
    try:
        os.replace(source, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise

    tmp_destination = destination.with_name(f"{destination.name}.part-{uuid.uuid4().hex}")
    try:
        with source.open("rb") as source_handle, tmp_destination.open("wb") as tmp_handle:
            shutil.copyfileobj(source_handle, tmp_handle)
            tmp_handle.flush()
            os.fsync(tmp_handle.fileno())
        # Dentro del volumen de medios origen y destino comparten
        # dispositivo: este `os.replace` sí es atómico, y es el que la pool
        # observa. Va dentro del mismo `try`: si fallara (disco lleno,
        # permisos) el `.part-*` tampoco debe sobrevivir, por el mismo
        # motivo que si hubiera fallado la copia.
        os.replace(tmp_destination, destination)
    except BaseException:
        tmp_destination.unlink(missing_ok=True)
        raise

    _fsync_directory(destination.parent)
    # Solo se borra el temporal de `/data/tmp` tras confirmar que la copia
    # ya quedó publicada -- si algo de arriba hubiera fallado, el original
    # sigue intacto en su sitio para reintentar.
    source.unlink()


async def publish_audio(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    downloaded_file: Path,
    expected_duration_ms: int,
    source_kind: str,
    source_ref: str,
    acquired_by_source_id: str | None,
    media_root: Path = _DEFAULT_MEDIA_AUDIO_ROOT,
    ffprobe_binary: Path = _DEFAULT_FFPROBE_BINARY,
    run_ffprobe: FfprobeRunner | None = None,
    duration_tolerance_ms: int = _DEFAULT_DURATION_TOLERANCE_MS,
    is_primary: bool = True,
    clock: Callable[[], datetime] | None = None,
) -> PublishedAudioAsset:
    """Publica atómicamente un fichero ya descargado y lo enlaza a `track_id`.

    `connection` ya está dentro de una transacción abierta por quien llama
    (mismo patrón que `matching/store.py`): este módulo no decide cuándo
    confirmar, solo qué escribir. El `rename` del sistema de ficheros, en
    cambio, no participa de esa transacción -- no hay "rollback" de un
    `os.replace` -- y por eso el orden importa de verdad: si el `INSERT`
    fallara o la transacción se deshiciera **después** del `rename`, el
    fichero seguiría en su sitio pero sin fila que lo anuncie, que es un
    desperdicio de disco corregible por reconciliación; la situación
    prohibida es la inversa (fila `available` sin fichero), y este orden la
    hace imposible.

    Lanza `AudioValidationError` (pasos 1-2) si la medición no pasa: no se
    toca el sistema de ficheros ni la base de datos en absoluto, el fichero
    temporal queda donde estaba para que quien llama decida qué hacer con él.
    """
    probed = await probe_audio(
        downloaded_file, ffprobe_binary=ffprobe_binary, run_ffprobe=run_ffprobe
    )
    _validate_duration(
        measured_ms=probed.duration_ms_measured,
        expected_ms=expected_duration_ms,
        tolerance_ms=duration_tolerance_ms,
    )

    byte_size = downloaded_file.stat().st_size
    # H-5 (auditoría de seguridad M13): `_sha256_of_file` lee en bloques
    # síncronos y `_publish_bytes_to_destination` hace `shutil.copyfileobj` +
    # `fsync` también síncronos -- ambas, llamadas sin `to_thread`, bloquean
    # el bucle de eventos del worker mientras corren. `_heartbeat_loop` vive
    # de ese mismo bucle (`await asyncio.sleep(...)` entre renovaciones), así
    # que un bucle bloqueado es un heartbeat que no renueva el lease: con un
    # fichero grande o un volumen lento, el lease puede vencer **mientras la
    # descarga va bien**, y el reaper la reencola y sube `lease_recoveries`
    # hasta envenenarla a los `max_lease_recoveries` -- una descarga correcta
    # acabando como job envenenado. El camino `EXDEV` (copia completa, ver el
    # docstring de `_publish_bytes_to_destination`) es el que corre en
    # producción, así que esta ventana es la normal, no un caso raro. `to_thread`
    # aquí no tiene el riesgo de saturación de M11-3
    # (`providers/youtube_music.py`): ese hallazgo es del proceso `api`, donde
    # el ejecutor por defecto también sirve el hasheo de contraseñas bajo
    # muchas peticiones concurrentes; este módulo vive en el proceso `worker`
    # (`worker/main.py`), que no hashea contraseñas y procesa un job a la vez
    # por instancia de `AcquisitionWorker`, así que no hay nada con lo que
    # ese ejecutor compartido pueda saturarse.
    content_sha256 = await asyncio.to_thread(_sha256_of_file, downloaded_file)
    container = _derive_container(downloaded_file)
    destination = _destination_path(media_root, content_sha256, container)

    # Paso 4, antes que el paso 5 (ver el docstring del módulo): el `rename`
    # al layout definitivo siempre ocurre antes de que cualquier fila diga
    # `state = 'available'`.
    destination.parent.mkdir(parents=True, exist_ok=True)
    # `_publish_bytes_to_destination` intenta `os.replace` directo primero
    # (atómico; POSIX `rename(2)`, en Windows `MoveFileEx` con
    # `MOVEFILE_REPLACE_EXISTING`) y solo cae a copiar+renombrar dentro del
    # volumen de medios si cruza dispositivos (ver su docstring: medido en
    # producción, no una precaución teórica). En cualquiera de los dos
    # caminos, si el destino ya existe lo sustituye sin lanzar: eso es la
    # deduplicación de bytes funcionando (ADR-0004 §3), no un error -- si el
    # destino ya estaba ahí es porque otro job bajó exactamente el mismo
    # contenido, su hash coincide con el nuestro por construcción, y
    # sobrescribir con bytes idénticos no cambia nada observable.
    # `to_thread`, mismo motivo que el hash de arriba: `shutil.copyfileobj` +
    # `os.fsync` del camino `EXDEV` son síncronos y, sin esto, bloquearían el
    # heartbeat exactamente igual.
    await asyncio.to_thread(_publish_bytes_to_destination, downloaded_file, destination)

    now = (clock or (lambda: datetime.now(timezone.utc)))()
    candidate_asset_id = uuid.uuid4()
    inserted_asset_id = await connection.scalar(
        _INSERT_AUDIO_ASSET_SQL,
        {
            "id": candidate_asset_id,
            "content_sha256": content_sha256,
            "storage_ref": _storage_ref(content_sha256, container),
            "byte_size": byte_size,
            "container": container,
            "codec": probed.codec,
            "bitrate_bps": probed.bitrate_bps,
            "sample_rate_hz": probed.sample_rate_hz,
            "channels": probed.channels,
            "duration_ms_measured": probed.duration_ms_measured,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "acquired_at": now,
            "acquired_by_source_id": acquired_by_source_id,
        },
    )

    if inserted_asset_id is not None:
        final_asset_id = inserted_asset_id
        reused_existing_asset = False
    else:
        # Perdimos la carrera de bytes (D-69): otra publicación, concurrente
        # o anterior, ya insertó esta misma `content_sha256`. No es un fallo:
        # se reutiliza su fila en vez de duplicar o abortar la publicación de
        # este job -- el fichero de este job ya quedó descartado por el
        # `os.replace` de arriba, que sobrescribió con bytes idénticos.
        final_asset_id = await connection.scalar(
            _SELECT_ASSET_ID_BY_HASH_SQL, {"content_sha256": content_sha256}
        )
        if final_asset_id is None:
            # No debería poder pasar: el índice único de `content_sha256`
            # garantiza que, si nuestro INSERT chocó, hay una fila viva con
            # ese hash. Mismo criterio que `acquisition/service.py` para
            # "no debería poder pasar": un error explícito, no un asset
            # inventado.
            raise DatabaseUnavailableError(
                "El INSERT de audio_asset chocó por content_sha256 pero no "
                "se encontró ninguna fila con ese hash."
            )
        reused_existing_asset = True

    await connection.execute(
        _INSERT_TRACK_ASSET_SQL,
        {
            "track_id": track_id,
            "asset_id": final_asset_id,
            "is_primary": is_primary,
            "bound_at": now,
        },
    )

    return PublishedAudioAsset(
        asset_id=final_asset_id,
        track_id=track_id,
        content_sha256=content_sha256,
        storage_ref=_storage_ref(content_sha256, container),
        byte_size=byte_size,
        reused_existing_asset=reused_existing_asset,
    )
