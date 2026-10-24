"""`acquisition/publication.py`: parseo de `ffprobe`, validación y orquestación.

`ffprobe` no está instalado en este host (solo en la imagen del worker,
según la nota del encargo), así que ninguna prueba de aquí ejecuta el
binario real: `run_ffprobe` se sustituye siempre por un doble que devuelve
texto ya canónico. Lo que importa probar -- y lo que de verdad arriesga
guardar un dato falso -- es el parseo y la validación (forma de los
streams, duración); la escritura en base de datos se comprueba con un
`AsyncConnection` doble (mismo patrón que `test_acquisition_withdraw.py`),
nunca contra PostgreSQL real -- eso es integración, encargo aparte.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import publication
from melora.acquisition.models import FailureClass
from melora.acquisition.publication import (
    AudioValidationError,
    PublishedAudioAsset,
    _count_stream_lines,
    _default_ffprobe_runner,
    _derive_container,
    _destination_path,
    _parse_metadata,
    _publish_bytes_to_destination,
    _sha256_of_file,
    _storage_ref,
    _validate_duration,
    _validate_stream_shape,
    probe_audio,
    publish_audio,
)

# ---------------------------------------------------------------------------
# Fixture de metadatos: el fichero "bueno" medido por el encargo (opus/webm).
# ---------------------------------------------------------------------------

_GOOD_METADATA_JSON = json.dumps(
    {
        "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
        "format": {"format_name": "matroska,webm", "duration": "149.181000", "bit_rate": "125097"},
    }
)


def _good_probed_audio():
    return _parse_metadata(_GOOD_METADATA_JSON)


# ---------------------------------------------------------------------------
# _count_stream_lines
# ---------------------------------------------------------------------------


def test_count_stream_lines_cuenta_lineas_no_vacias():
    assert _count_stream_lines("0\n") == 1
    assert _count_stream_lines("") == 0
    assert _count_stream_lines("0\n1\n") == 2
    assert _count_stream_lines("\n\n") == 0


# ---------------------------------------------------------------------------
# _parse_metadata
# ---------------------------------------------------------------------------


def test_parse_metadata_fichero_bueno_opus_webm():
    probed = _good_probed_audio()
    assert probed.codec == "opus"
    assert probed.sample_rate_hz == 48000
    assert probed.channels == 2
    assert probed.bitrate_bps == 125097
    assert probed.duration_ms_measured == 149181
    assert probed.format_name_raw == "matroska,webm"


def test_parse_metadata_json_invalido():
    with pytest.raises(AudioValidationError):
        _parse_metadata("esto no es json")


def test_parse_metadata_sin_streams():
    payload = json.dumps({"streams": [], "format": {"duration": "1", "bit_rate": "1", "format_name": "x"}})
    with pytest.raises(AudioValidationError):
        _parse_metadata(payload)


def test_parse_metadata_bit_rate_na_no_se_inventa_un_numero():
    """El caso real medido: ffprobe da `"N/A"` cuando no sabe el bitrate.
    Convertirlo en 0 sería un dato falso (D-37); se rechaza en su lugar.
    """
    payload = json.dumps(
        {
            "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
            "format": {"format_name": "matroska,webm", "duration": "149.18", "bit_rate": "N/A"},
        }
    )
    with pytest.raises(AudioValidationError):
        _parse_metadata(payload)


def test_parse_metadata_campo_ausente():
    payload = json.dumps(
        {
            "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
            "format": {"format_name": "matroska,webm", "duration": "149.18"},
        }
    )
    with pytest.raises(AudioValidationError):
        _parse_metadata(payload)


# ---------------------------------------------------------------------------
# _validate_stream_shape
# ---------------------------------------------------------------------------


def test_validate_stream_shape_acepta_un_audio_cero_video():
    _validate_stream_shape(video_stream_count=0, audio_stream_count=1)


def test_validate_stream_shape_rechaza_video_pegado():
    """El caso medido: un `.mp4` con un stream de vídeo pegado. El bitrate
    de formato (106 379) sería un dato falso si se aceptara este fichero.
    """
    with pytest.raises(AudioValidationError):
        _validate_stream_shape(video_stream_count=1, audio_stream_count=1)


@pytest.mark.parametrize("audio_count", [0, 2])
def test_validate_stream_shape_rechaza_distinto_de_un_audio(audio_count):
    with pytest.raises(AudioValidationError):
        _validate_stream_shape(video_stream_count=0, audio_stream_count=audio_count)


# ---------------------------------------------------------------------------
# _validate_duration
# ---------------------------------------------------------------------------


def test_validate_duration_dentro_de_tolerancia_no_lanza():
    _validate_duration(measured_ms=149181, expected_ms=149000, tolerance_ms=15000)


def test_validate_duration_fuera_de_tolerancia_lanza():
    with pytest.raises(AudioValidationError):
        _validate_duration(measured_ms=149181, expected_ms=100000, tolerance_ms=15000)


def test_validate_duration_en_el_limite_exacto_no_lanza():
    # delta == tolerancia: "hasta aquí se permite" (matching/settings.py).
    _validate_duration(measured_ms=115000, expected_ms=100000, tolerance_ms=15000)


# ---------------------------------------------------------------------------
# _derive_container
# ---------------------------------------------------------------------------


def test_derive_container_usa_la_extension_del_fichero(tmp_path: Path):
    assert _derive_container(tmp_path / "abc.webm") == "webm"
    assert _derive_container(tmp_path / "abc.WEBM") == "webm"
    assert _derive_container(tmp_path / "abc.m4a") == "m4a"


def test_derive_container_sin_extension_lanza(tmp_path: Path):
    with pytest.raises(ValueError):
        _derive_container(tmp_path / "sin_extension")


# ---------------------------------------------------------------------------
# _destination_path / _storage_ref
# ---------------------------------------------------------------------------


def test_destination_path_sigue_el_layout_de_adr_0004():
    content_sha256 = "ab" + "cd" + "e" * 60
    destination = _destination_path(Path("/data/media/audio"), content_sha256, "webm")
    assert destination == Path("/data/media/audio/ab/cd") / f"{content_sha256}.webm"


def test_storage_ref_es_relativo_y_no_lleva_barra_inicial():
    content_sha256 = "ab" + "cd" + "e" * 60
    storage_ref = _storage_ref(content_sha256, "webm")
    assert storage_ref == f"audio/ab/cd/{content_sha256}.webm"
    assert not storage_ref.startswith("/")


# ---------------------------------------------------------------------------
# _sha256_of_file
# ---------------------------------------------------------------------------


def test_sha256_of_file_coincide_con_hashlib(tmp_path: Path):
    payload = b"contenido de prueba, no es audio de verdad"
    file_path = tmp_path / "fichero.bin"
    file_path.write_bytes(payload)

    assert _sha256_of_file(file_path) == hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# probe_audio: orquesta las llamadas a ffprobe (dobladas)
# ---------------------------------------------------------------------------


def _fake_runner(responses_by_select_streams: dict[str | None, tuple[int, bytes, bytes]]):
    """Un doble de `FfprobeRunner`: decide qué responder mirando el valor
    que sigue a `-select_streams` en el argv (o `None` para la llamada de
    metadatos, que usa `a:0`, no `v` ni `a` a secas).
    """

    calls: list[list[str]] = []

    async def runner(argv):
        calls.append(list(argv))
        if "-select_streams" in argv:
            idx = argv.index("-select_streams")
            flag = argv[idx + 1]
        else:
            flag = None
        key = "v" if flag == "v" else "a" if flag == "a" else None
        return responses_by_select_streams[key]

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


@pytest.mark.asyncio
async def test_probe_audio_camino_feliz_hace_las_tres_llamadas_en_orden(tmp_path: Path):
    file_path = tmp_path / "pista.webm"
    file_path.write_bytes(b"x")

    runner = _fake_runner(
        {
            "v": (0, b"", b""),
            "a": (0, b"0\n", b""),
            None: (0, _GOOD_METADATA_JSON.encode("utf-8"), b""),
        }
    )

    probed = await probe_audio(file_path, run_ffprobe=runner)

    assert probed.codec == "opus"
    assert probed.bitrate_bps == 125097
    # Tres llamadas, en el orden: vídeo, audio, metadatos.
    assert len(runner.calls) == 3
    assert runner.calls[0][runner.calls[0].index("-select_streams") + 1] == "v"
    assert runner.calls[1][runner.calls[1].index("-select_streams") + 1] == "a"
    assert runner.calls[2][runner.calls[2].index("-select_streams") + 1] == "a:0"


@pytest.mark.asyncio
async def test_probe_audio_con_video_pegado_no_pide_metadatos(tmp_path: Path):
    """Corta en dos llamadas: si la forma ya es inválida, pedir metadatos
    sería un subproceso de más para un resultado que se descarta igual.
    """
    file_path = tmp_path / "pista.mp4"
    file_path.write_bytes(b"x")

    runner = _fake_runner(
        {
            "v": (0, b"0\n", b""),
            "a": (0, b"0\n", b""),
            None: (0, _GOOD_METADATA_JSON.encode("utf-8"), b""),
        }
    )

    with pytest.raises(AudioValidationError):
        await probe_audio(file_path, run_ffprobe=runner)

    assert len(runner.calls) == 2


@pytest.mark.asyncio
async def test_probe_audio_ffprobe_con_codigo_de_salida_distinto_de_cero(tmp_path: Path):
    file_path = tmp_path / "pista.webm"
    file_path.write_bytes(b"x")

    async def runner(argv):
        return (1, b"", b"Invalid data found when processing input")

    with pytest.raises(AudioValidationError):
        await probe_audio(file_path, run_ffprobe=runner)


# ---------------------------------------------------------------------------
# _default_ffprobe_runner: H-1 (auditoría de seguridad M13) -- el subproceso
# real de ffprobe, a diferencia del resto de este fichero, que dobla
# `run_ffprobe` (ffprobe no está instalado en este host).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_default_ffprobe_runner_pasa_env_explicito_sin_variables_melora(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirmado ejecutando un hijo real y preguntándole qué veía (ver el
    docstring de `melora.platform.subprocess_env.minimal_subprocess_env`):
    sin `env=` explícito, `create_subprocess_exec` pasa `os.environ` entero,
    y el proceso worker tiene ahí `MELORA_DB_WORKER_PASSWORD`. Esta prueba
    fija la regresión para `_default_ffprobe_runner`, la tercera de las tres
    llamadas a subproceso de la cadena de adquisición.
    """
    monkeypatch.setenv("MELORA_DB_WORKER_PASSWORD", "x" * 32)

    class _FakeProcess:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b""

    captured_kwargs: dict[str, object] = {}

    async def _fake_create_subprocess_exec(*args: object, **kwargs: object) -> _FakeProcess:
        captured_kwargs.update(kwargs)
        return _FakeProcess()

    import asyncio as asyncio_module

    monkeypatch.setattr(
        asyncio_module, "create_subprocess_exec", _fake_create_subprocess_exec
    )

    await _default_ffprobe_runner(["ffprobe", "-v", "error"])

    passed_env = captured_kwargs.get("env")
    assert passed_env is not None, "falta env= explícito; el hijo heredaría os.environ entero"
    assert isinstance(passed_env, dict)
    leaked = [key for key in passed_env if key.startswith("MELORA_")]
    assert leaked == [], f"variables MELORA_* filtradas al subproceso: {leaked}"


class _HangingProcess:
    returncode = None

    def __init__(self) -> None:
        self.killed = False
        self.waited = False

    async def communicate(self) -> tuple[bytes, bytes]:
        await asyncio.sleep(60)
        return b"", b""

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        assert self.killed, "se espera a un proceso que no se ha matado"
        self.waited = True
        return -9


def _patch_hanging_process(monkeypatch: pytest.MonkeyPatch) -> _HangingProcess:
    process = _HangingProcess()

    async def _fake_create_subprocess_exec(*args: object, **kwargs: object) -> _HangingProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_create_subprocess_exec)
    return process


@pytest.mark.asyncio
async def test_ffprobe_colgado_vence_el_plazo_y_es_fallo_de_validacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutación: quitar `asyncio.wait_for` (queda colgado, lo corta el timeout
    de la prueba) o quitar `process.kill()` (el doble falla en `wait`)."""
    monkeypatch.setattr(publication, "_FFPROBE_TIMEOUT_SECONDS", 0.05)
    process = _patch_hanging_process(monkeypatch)

    with pytest.raises(AudioValidationError, match="no terminó"):
        await asyncio.wait_for(_default_ffprobe_runner(["ffprobe"]), timeout=5)

    assert process.killed and process.waited


@pytest.mark.asyncio
async def test_ffprobe_cancelado_mata_el_proceso_y_relanza_la_cancelacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _patch_hanging_process(monkeypatch)

    task = asyncio.create_task(_default_ffprobe_runner(["ffprobe"]))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)

    assert process.killed and process.waited


# ---------------------------------------------------------------------------
# publish_audio: orquestación completa con una conexión doblada.
# ---------------------------------------------------------------------------


def _good_runner():
    return _fake_runner(
        {
            "v": (0, b"", b""),
            "a": (0, b"0\n", b""),
            None: (0, _GOOD_METADATA_JSON.encode("utf-8"), b""),
        }
    )


@pytest.mark.asyncio
async def test_publish_audio_camino_feliz_renombra_antes_de_escribir_en_bd(tmp_path: Path):
    downloaded_file = tmp_path / "tmp_job" / "abc123.webm"
    downloaded_file.parent.mkdir(parents=True)
    payload = b"contenido de audio simulado"
    downloaded_file.write_bytes(payload)

    media_root = tmp_path / "media" / "audio"
    track_id = uuid.uuid4()
    new_asset_id = uuid.uuid4()

    connection = AsyncMock()
    connection.scalar = AsyncMock(return_value=new_asset_id)
    connection.execute = AsyncMock()

    result = await publish_audio(
        connection,
        track_id=track_id,
        downloaded_file=downloaded_file,
        expected_duration_ms=149000,
        source_kind="youtube_music",
        source_ref="dQw4w9WgXcQ",
        acquired_by_source_id=None,
        media_root=media_root,
        run_ffprobe=_good_runner(),
    )

    expected_sha256 = hashlib.sha256(payload).hexdigest()
    expected_destination = media_root / expected_sha256[0:2] / expected_sha256[2:4] / f"{expected_sha256}.webm"

    # Paso 4 (rename) sí ocurrió, y el temporal ya no está: eso solo se
    # puede comprobar si de verdad pasó antes de que la función devolviera.
    assert not downloaded_file.exists()
    assert expected_destination.read_bytes() == payload

    assert isinstance(result, PublishedAudioAsset)
    assert result.asset_id == new_asset_id
    assert result.reused_existing_asset is False
    assert result.content_sha256 == expected_sha256
    assert result.storage_ref == f"audio/{expected_sha256[0:2]}/{expected_sha256[2:4]}/{expected_sha256}.webm"

    # El INSERT de audio_asset llevó los metadatos medidos, no inventados.
    insert_args = connection.scalar.call_args_list[0]
    params = insert_args.args[1]
    assert params["codec"] == "opus"
    assert params["bitrate_bps"] == 125097
    assert params["sample_rate_hz"] == 48000
    assert params["channels"] == 2
    assert params["container"] == "webm"
    assert params["content_sha256"] == expected_sha256

    # track_asset se enlazó al asset recién creado.
    track_asset_args = connection.execute.call_args_list[0]
    track_asset_params = track_asset_args.args[1]
    assert track_asset_params["track_id"] == track_id
    assert track_asset_params["asset_id"] == new_asset_id
    assert track_asset_params["is_primary"] is True


@pytest.mark.asyncio
async def test_publish_audio_falla_validacion_sin_tocar_disco_ni_bd(tmp_path: Path):
    """Si la medición no pasa, no se publica nada (orden del encargo): ni
    `rename`, ni `INSERT`. El temporal queda donde estaba.
    """
    downloaded_file = tmp_path / "tmp_job" / "abc123.mp4"
    downloaded_file.parent.mkdir(parents=True)
    downloaded_file.write_bytes(b"contenido con video pegado")

    connection = AsyncMock()
    connection.scalar = AsyncMock()
    connection.execute = AsyncMock()

    runner = _fake_runner(
        {
            "v": (0, b"0\n", b""),  # hay un stream de vídeo: forma inválida
            "a": (0, b"0\n", b""),
            None: (0, _GOOD_METADATA_JSON.encode("utf-8"), b""),
        }
    )

    with pytest.raises(AudioValidationError) as excinfo:
        await publish_audio(
            connection,
            track_id=uuid.uuid4(),
            downloaded_file=downloaded_file,
            expected_duration_ms=149000,
            source_kind="youtube_music",
            source_ref="dQw4w9WgXcQ",
            acquired_by_source_id=None,
            media_root=tmp_path / "media" / "audio",
            run_ffprobe=runner,
        )

    assert excinfo.value.failure_class is FailureClass.VALIDATION
    assert downloaded_file.exists()
    connection.scalar.assert_not_called()
    connection.execute.assert_not_called()


@pytest.mark.asyncio
async def test_publish_audio_duplicado_de_bytes_reutiliza_el_asset_existente(tmp_path: Path):
    """El `INSERT ... ON CONFLICT DO NOTHING` no devuelve fila: otra
    publicación (de este job o de otro, antes o en carrera) ya tiene esta
    `content_sha256`. Se reutiliza su id en vez de duplicar o fallar.
    """
    downloaded_file = tmp_path / "tmp_job" / "abc123.webm"
    downloaded_file.parent.mkdir(parents=True)
    payload = b"bytes que ya existian en la pool"
    downloaded_file.write_bytes(payload)

    media_root = tmp_path / "media" / "audio"
    existing_asset_id = uuid.uuid4()

    connection = AsyncMock()
    # Primera llamada a scalar: el INSERT, sin fila (conflicto). Segunda: el
    # SELECT por hash, que sí encuentra la fila existente.
    connection.scalar = AsyncMock(side_effect=[None, existing_asset_id])
    connection.execute = AsyncMock()

    result = await publish_audio(
        connection,
        track_id=uuid.uuid4(),
        downloaded_file=downloaded_file,
        expected_duration_ms=149000,
        source_kind="youtube_music",
        source_ref="dQw4w9WgXcQ",
        acquired_by_source_id=None,
        media_root=media_root,
        run_ffprobe=_good_runner(),
    )

    assert result.asset_id == existing_asset_id
    assert result.reused_existing_asset is True
    # El enlace sigue haciéndose, con el asset reutilizado.
    track_asset_params = connection.execute.call_args_list[0].args[1]
    assert track_asset_params["asset_id"] == existing_asset_id


@pytest.mark.asyncio
async def test_publish_audio_destino_ya_existente_no_es_error(tmp_path: Path):
    """El caso del encargo: otro job ya dejó el fichero final con los mismos
    bytes. `os.replace` lo sustituye sin lanzar -- sobrescribir con bytes
    idénticos no cambia nada observable.
    """
    downloaded_file = tmp_path / "tmp_job" / "abc123.webm"
    downloaded_file.parent.mkdir(parents=True)
    payload = b"bytes duplicados"
    downloaded_file.write_bytes(payload)

    expected_sha256 = hashlib.sha256(payload).hexdigest()
    media_root = tmp_path / "media" / "audio"
    existing_destination = media_root / expected_sha256[0:2] / expected_sha256[2:4] / f"{expected_sha256}.webm"
    existing_destination.parent.mkdir(parents=True)
    existing_destination.write_bytes(payload)

    connection = AsyncMock()
    connection.scalar = AsyncMock(return_value=uuid.uuid4())
    connection.execute = AsyncMock()

    result = await publish_audio(
        connection,
        track_id=uuid.uuid4(),
        downloaded_file=downloaded_file,
        expected_duration_ms=149000,
        source_kind="youtube_music",
        source_ref="dQw4w9WgXcQ",
        acquired_by_source_id=None,
        media_root=media_root,
        run_ffprobe=_good_runner(),
    )

    assert existing_destination.read_bytes() == payload
    assert not downloaded_file.exists()
    assert result.content_sha256 == expected_sha256


# ---------------------------------------------------------------------------
# _publish_bytes_to_destination: el fallback a EXDEV.
#
# Encontrado el 2026-10-12 ejecutando una descarga real dentro del
# contenedor: `/data/tmp` (overlay) y `/data/media` (volumen) son
# dispositivos distintos, y `os.replace` entre ambos falla con
# `OSError(errno.EXDEV)`. No se puede provocar un EXDEV real dentro de un
# solo sistema de ficheros (que es todo lo que hay en este host de
# pruebas), así que se dobla `os.replace` para que lo lance la primera vez.
# ---------------------------------------------------------------------------


def test_publish_bytes_to_destination_camino_rapido_no_copia_si_replace_no_falla(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    source = tmp_path / "origen.webm"
    source.write_bytes(b"bytes de origen")
    destination = tmp_path / "destino" / "final.webm"
    destination.parent.mkdir()

    def _fail_if_called(*args, **kwargs):
        raise AssertionError("no debería copiar cuando os.replace no falla")

    monkeypatch.setattr(shutil, "copyfileobj", _fail_if_called)

    _publish_bytes_to_destination(source, destination)

    assert destination.read_bytes() == b"bytes de origen"
    assert not source.exists()
    assert list(destination.parent.glob("*.part-*")) == []


def test_publish_bytes_to_destination_cae_al_fallback_si_replace_lanza_exdev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    source = tmp_path / "origen.webm"
    payload = b"bytes que cruzan de /data/tmp a /data/media"
    source.write_bytes(payload)
    destination = tmp_path / "destino" / "final.webm"
    destination.parent.mkdir()

    real_replace = os.replace
    replace_calls: list[tuple[Path, Path]] = []

    def fake_replace(src, dst):
        replace_calls.append((Path(src), Path(dst)))
        if len(replace_calls) == 1:
            # El primer intento es el directo origen -> destino: el que en
            # producción cruza de la capa del contenedor al volumen.
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fake_replace)

    _publish_bytes_to_destination(source, destination)

    assert destination.read_bytes() == payload
    assert not source.exists()
    # Ningún `.part-*` huérfano: el segundo `os.replace` (dentro del mismo
    # volumen de medios) lo consumió al renombrarlo a su nombre final.
    assert list(destination.parent.glob("*.part-*")) == []
    # Dos intentos de `os.replace`: el directo (EXDEV) y el del fallback.
    assert len(replace_calls) == 2


def test_publish_bytes_to_destination_no_copia_siempre_solo_cuando_hace_falta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Contraparte del anterior: cuando sí hace falta el fallback, la copia
    se invoca exactamente una vez, no en cada llamada por costumbre.
    """
    source = tmp_path / "origen.webm"
    source.write_bytes(b"contenido")
    destination = tmp_path / "destino" / "final.webm"
    destination.parent.mkdir()

    def always_exdev(src, dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "replace", always_exdev)

    copy_calls = []
    real_copyfileobj = shutil.copyfileobj

    def counting_copyfileobj(*args, **kwargs):
        copy_calls.append(1)
        return real_copyfileobj(*args, **kwargs)

    monkeypatch.setattr(shutil, "copyfileobj", counting_copyfileobj)

    with pytest.raises(OSError):
        # `os.replace` siempre lanza EXDEV en esta prueba, incluso para el
        # `rename` final dentro del propio volumen -- es intencional: solo
        # queremos aislar que la copia se intentó una única vez antes de
        # que el fallback mismo fallara, no verificar el camino feliz
        # completo (ya cubierto arriba).
        _publish_bytes_to_destination(source, destination)

    assert len(copy_calls) == 1
    # El `rename` final también falló (EXDEV a secas), y tampoco ahí debe
    # sobrevivir el `.part-*`.
    assert list(destination.parent.glob("*.part-*")) == []


def test_publish_bytes_to_destination_fallo_a_mitad_de_copia_limpia_el_part_y_propaga(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    source = tmp_path / "origen.webm"
    source.write_bytes(b"bytes que no van a llegar completos")
    destination = tmp_path / "destino" / "final.webm"
    destination.parent.mkdir()

    def always_exdev(src, dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "replace", always_exdev)

    def broken_copyfileobj(source_handle, tmp_handle):
        tmp_handle.write(b"incompleto")
        raise RuntimeError("fallo simulado a mitad de la copia")

    monkeypatch.setattr(shutil, "copyfileobj", broken_copyfileobj)

    with pytest.raises(RuntimeError, match="fallo simulado"):
        _publish_bytes_to_destination(source, destination)

    # Ni rastro del temporal en el directorio de destino, y el origen sigue
    # intacto (no se tocó, para poder reintentar).
    assert list(destination.parent.glob("*.part-*")) == []
    assert not destination.exists()
    assert source.read_bytes() == b"bytes que no van a llegar completos"


# ---------------------------------------------------------------------------
# publish_audio: el camino EXDEV también desde la orquestación completa.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_publish_audio_cae_al_fallback_exdev_y_publica_bytes_correctos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Caso del encargo de punta a punta: `os.replace` falla con EXDEV la
    primera vez (el `rename` directo) y funciona la segunda (el del
    fallback, ya dentro del mismo volumen de medios).
    """
    downloaded_file = tmp_path / "tmp_job" / "abc123.webm"
    downloaded_file.parent.mkdir(parents=True)
    payload = b"bytes que cruzan de /data/tmp a /data/media"
    downloaded_file.write_bytes(payload)

    media_root = tmp_path / "media" / "audio"

    real_replace = os.replace
    replace_calls: list[tuple[Path, Path]] = []

    def fake_replace(src, dst):
        replace_calls.append((Path(src), Path(dst)))
        if len(replace_calls) == 1:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fake_replace)

    connection = AsyncMock()
    connection.scalar = AsyncMock(return_value=uuid.uuid4())
    connection.execute = AsyncMock()

    result = await publish_audio(
        connection,
        track_id=uuid.uuid4(),
        downloaded_file=downloaded_file,
        expected_duration_ms=149000,
        source_kind="youtube_music",
        source_ref="dQw4w9WgXcQ",
        acquired_by_source_id=None,
        media_root=media_root,
        run_ffprobe=_good_runner(),
    )

    expected_sha256 = hashlib.sha256(payload).hexdigest()
    destination = media_root / expected_sha256[0:2] / expected_sha256[2:4] / f"{expected_sha256}.webm"

    assert destination.read_bytes() == payload
    assert not downloaded_file.exists()
    assert list(destination.parent.glob("*.part-*")) == []
    assert len(replace_calls) == 2
    assert result.content_sha256 == expected_sha256


# ---------------------------------------------------------------------------
# H-5 (auditoría de seguridad M13): el hash y la copia tienen que correr en
# un hilo aparte (`asyncio.to_thread`), no en el bucle de eventos.
# ---------------------------------------------------------------------------


#: Comprobado por mutación (informe de este encargo): con una sola prueba que
#: bloqueaba *las dos* llamadas (hash y copia) a la vez, quitar el `to_thread`
#: de **una sola** de ellas no bajaba el contador lo bastante -- la otra
#: llamada, todavía en su propio hilo, seguía cediendo el bucle el tiempo
#: suficiente para pasar el umbral (quitar solo el del hash: ~32 ticks, pasa
#: igual). Sólo quitar *las dos* lo delataba. Separadas en dos pruebas, cada
#: una bloquea **solo** la llamada que quiere vigilar y dejar la otra
#: instantánea -- así cada `to_thread` tiene una prueba que se pone roja por
#: sí sola si se quita, sin depender de que la otra llamada compense.
async def _run_publish_audio_with_ticker(
    tmp_path: Path, *, run_ffprobe=None
) -> int:
    """Ejecuta `publish_audio` con un "ticker" corriendo a la vez y devuelve
    cuántas veces avanzó. Factoriza lo que las dos pruebas de abajo comparten
    -- el propio `publish_audio`, la conexión doblada, el ticker -- dejando
    que cada una sólo decida qué bloquea y qué no.
    """
    downloaded_file = tmp_path / "tmp_job" / "pista.webm"
    downloaded_file.parent.mkdir(parents=True)
    downloaded_file.write_bytes(b"contenido de prueba, no es audio de verdad")

    connection = AsyncMock()
    connection.scalar = AsyncMock(return_value=uuid.uuid4())
    connection.execute = AsyncMock()

    tick_count = 0
    stop = False

    async def _ticker() -> None:
        nonlocal tick_count
        while not stop:
            await asyncio.sleep(0.01)
            tick_count += 1

    ticker_task = asyncio.create_task(_ticker())
    try:
        await publish_audio(
            connection,
            track_id=uuid.uuid4(),
            downloaded_file=downloaded_file,
            expected_duration_ms=149000,
            source_kind="youtube_music",
            source_ref="dQw4w9WgXcQ",
            acquired_by_source_id=None,
            media_root=tmp_path / "media" / "audio",
            run_ffprobe=run_ffprobe or _good_runner(),
        )
    finally:
        stop = True
        await ticker_task
    return tick_count


#: ~0.2 s bloqueados con un tick cada ~0.01 s: si la llamada vigilada de
#: verdad corrió en un hilo aparte, el bucle de eventos siguió libre mientras
#: tanto y el contador avanzó muchas veces (~20 en el caso ideal). El umbral
#: se deja bajo (10) para no ser frágil frente a jitter del scheduler, sin
#: dejar pasar el caso roto (0 o casi 0 ticks, que es lo que daría un bucle
#: bloqueado por *esta* llamada en concreto).
_BLOCK_SECONDS = 0.2
_MIN_TICKS = 10


@pytest.mark.asyncio
async def test_hash_no_bloquea_el_bucle_de_eventos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si `_sha256_of_file` corriera sin `to_thread`, bloquearía el bucle de
    eventos del worker -- y con él `_heartbeat_loop` (`worker.py`), que vive
    del mismo bucle. Ver el docstring de módulo de H-5 para el escenario
    completo (lease que vence mientras la descarga va bien).

    Sólo el hash bloquea aquí (0.2 s); la copia es instantánea -- así un
    `to_thread` quitado *solo* del hash no puede esconderse detrás de los
    ticks que cedería la copia si ésta también bloqueara.
    """

    def _blocking_hash(path: Path) -> str:
        time.sleep(_BLOCK_SECONDS)
        return "a" * 64

    def _instant_copy(source: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.read_bytes())
        source.unlink()

    monkeypatch.setattr(publication, "_sha256_of_file", _blocking_hash)
    monkeypatch.setattr(publication, "_publish_bytes_to_destination", _instant_copy)

    tick_count = await _run_publish_audio_with_ticker(tmp_path)

    assert tick_count >= _MIN_TICKS, (
        f"solo {tick_count} ticks durante el hash: parece estar bloqueando "
        "el bucle de eventos (falta to_thread)"
    )


@pytest.mark.asyncio
async def test_copia_no_bloquea_el_bucle_de_eventos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Misma propiedad que la prueba gemela de arriba, para
    `_publish_bytes_to_destination` -- el camino `EXDEV` (copia completa) es
    el que corre en producción (ver el docstring del módulo), así que esta
    ventana es la normal, no un caso raro.

    Sólo la copia bloquea aquí; el hash es instantáneo, por la misma razón
    de aislamiento que la prueba gemela.
    """

    def _instant_hash(path: Path) -> str:
        return "a" * 64

    def _blocking_copy(source: Path, destination: Path) -> None:
        time.sleep(_BLOCK_SECONDS)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.read_bytes())
        source.unlink()

    monkeypatch.setattr(publication, "_sha256_of_file", _instant_hash)
    monkeypatch.setattr(publication, "_publish_bytes_to_destination", _blocking_copy)

    tick_count = await _run_publish_audio_with_ticker(tmp_path)

    assert tick_count >= _MIN_TICKS, (
        f"solo {tick_count} ticks durante la copia: parece estar bloqueando "
        "el bucle de eventos (falta to_thread)"
    )
