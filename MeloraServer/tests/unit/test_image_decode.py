"""Decodificador seguro (m27-artwork §1.4, S4a; auditoria M4)."""

from __future__ import annotations

import asyncio
import io
import struct
import threading
import zlib

import pytest
from PIL import Image

from melora.media import image_decode
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import ImageDecodeError, decode_artwork


def _encode(image: Image.Image, image_format: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=image_format, **options)
    return buffer.getvalue()


def _red(size: tuple[int, int] = (64, 64)) -> Image.Image:
    return Image.new("RGB", size, (200, 30, 30))


def _png_declaring(width: int, height: int) -> bytes:
    """PNG de unos 70 bytes que declara `width x height`: una bomba de descompresion."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


async def _decode(content: bytes, content_type: str, kind: str = "cover"):
    return await decode_artwork(ImageCpu(), content, content_type, kind)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("image_format", "content_type", "extension"),
    [("JPEG", "image/jpeg", "jpg"), ("PNG", "image/png", "png"), ("WEBP", "image/webp", "webp")],
)
async def test_los_tres_formatos_se_decodifican_y_la_extension_sale_del_formato(
    image_format: str, content_type: str, extension: str
) -> None:
    result = await _decode(_encode(_red(), image_format), content_type)

    assert (result.image_format, result.extension) == (image_format, extension)
    assert (result.width, result.height) == (64, 64)
    assert len(result.blurhash) == 28


async def test_content_type_falso_se_rechaza_y_no_decide_la_extension() -> None:
    with pytest.raises(ImageDecodeError) as caught:
        await _decode(_encode(_red(), "PNG"), "image/jpeg")

    assert caught.value.reason == "content_type_mismatch"


async def test_content_type_con_parametros_y_mayusculas_se_normaliza() -> None:
    result = await _decode(_encode(_red(), "PNG"), "Image/PNG; charset=binary")

    assert result.extension == "png"


async def test_un_formato_fuera_de_los_tres_se_rechaza() -> None:
    for image_format, content_type in (("GIF", "image/gif"), ("BMP", "image/bmp")):
        with pytest.raises(ImageDecodeError) as caught:
            await _decode(_encode(_red(), image_format), content_type)
        assert caught.value.reason == "unsupported_format"


async def test_pillow_solo_puede_cargar_los_tres_formatos(monkeypatch: pytest.MonkeyPatch) -> None:
    """La barrera real es `formats=`; la comprobacion posterior del formato es la segunda."""
    real_open = Image.open
    seen: list[object] = []

    def spy(*args: object, **kwargs: object):
        seen.append(kwargs.get("formats"))
        return real_open(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Image, "open", spy)
    with pytest.raises(ImageDecodeError):
        await _decode(_encode(_red(), "GIF"), "image/gif")

    assert seen == [["JPEG", "PNG", "WEBP"]]


async def test_bomba_declarada_en_un_fichero_minimo_falla_al_abrir() -> None:
    bomb = _png_declaring(60_000, 60_000)
    assert len(bomb) < 200

    with pytest.raises(ImageDecodeError) as caught:
        await _decode(bomb, "image/png")

    assert caught.value.reason == "decompression_bomb"


async def test_entre_el_tope_y_el_doble_el_aviso_de_pillow_es_error() -> None:
    """3000 x 1500 = 4,5 M: Pillow solo avisa; el aviso tiene que ser un error."""
    with pytest.raises(ImageDecodeError) as caught:
        await _decode(_png_declaring(3000, 1500), "image/png")

    assert caught.value.reason == "decompression_bomb"


async def test_lado_excesivo_con_pocos_pixeles_se_rechaza_por_la_cabecera() -> None:
    with pytest.raises(ImageDecodeError) as caught:
        await _decode(_encode(Image.new("L", (2001, 10)), "PNG"), "image/png")

    assert caught.value.reason == "dimensions_exceeded"


async def test_la_miniatura_tiene_tope_de_128_px_y_de_64_kib() -> None:
    ok = await _decode(_encode(_red((128, 128)), "PNG"), "image/png", "thumbnail")
    assert ok.width == 128

    with pytest.raises(ImageDecodeError) as side:
        await _decode(_encode(_red((129, 10)), "PNG"), "image/png", "thumbnail")
    assert side.value.reason == "dimensions_exceeded"

    with pytest.raises(ImageDecodeError) as size:
        await _decode(b"\x00" * (64 * 1024 + 1), "image/png", "thumbnail")
    assert size.value.reason == "too_many_bytes"


async def test_webp_y_png_animados_se_rechazan() -> None:
    frames = [_red((16, 16)), Image.new("RGB", (16, 16), (0, 0, 255))]
    webp = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=100)
    png = _encode(frames[0], "PNG", save_all=True, append_images=frames[1:], duration=100)

    for content, content_type in ((webp, "image/webp"), (png, "image/png")):
        with pytest.raises(ImageDecodeError) as caught:
            await _decode(content, content_type)
        assert caught.value.reason == "animated"


async def test_un_fichero_truncado_es_corrupto() -> None:
    content = _encode(Image.effect_noise((200, 200), 80).convert("RGB"), "PNG")

    with pytest.raises(ImageDecodeError) as caught:
        await _decode(content[: len(content) // 2], "image/png")

    assert caught.value.reason == "corrupt"


async def test_el_resultado_no_lleva_exif_ni_metadatos() -> None:
    exif = Image.Exif()
    exif[0x010E] = "descripcion privada"
    result = await _decode(_encode(_red(), "JPEG", exif=exif), "image/jpeg")

    assert set(result.__slots__) == {"image_format", "extension", "width", "height", "blurhash"}
    assert "privada" not in repr(result)


async def test_una_imagen_transparente_se_aplana_sobre_blanco() -> None:
    transparent = Image.new("RGBA", (32, 32), (0, 0, 0, 0))

    result = await _decode(_encode(transparent, "PNG"), "image/png")

    white = await _decode(_encode(Image.new("RGB", (32, 32), (255, 255, 255)), "PNG"), "image/png")
    assert result.blurhash == white.blurhash


async def test_pillow_corre_en_un_hilo_que_no_es_el_del_bucle() -> None:
    loop_thread = threading.get_ident()
    seen: list[int] = []
    real_open = Image.open

    def spy(*args: object, **kwargs: object):
        seen.append(threading.get_ident())
        return real_open(*args, **kwargs)  # type: ignore[arg-type]

    Image.open = spy  # type: ignore[assignment]
    try:
        await _decode(_encode(_red(), "PNG"), "image/png")
    finally:
        Image.open = real_open  # type: ignore[assignment]

    assert seen and seen[0] != loop_thread


async def test_image_cpu_nunca_ejecuta_mas_de_cuatro_a_la_vez() -> None:
    cpu = ImageCpu()
    lock = threading.Lock()
    running = peak = 0
    release = threading.Event()

    def work() -> None:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        release.wait(timeout=2)
        with lock:
            running -= 1

    tasks = [asyncio.create_task(cpu.run(work)) for _ in range(10)]
    await asyncio.sleep(0.2)
    release.set()
    await asyncio.gather(*tasks)

    assert peak == 4


def test_la_fijacion_de_los_topes_esta_puesta() -> None:
    assert Image.MAX_IMAGE_PIXELS == 4_000_000
    assert image_decode.MAX_IMAGE_PIXELS == 4_000_000
