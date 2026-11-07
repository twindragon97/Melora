"""M24a-1b S3: `process_avatar_sync` con imagenes hostiles generadas en la prueba (B8)."""

from __future__ import annotations

import io
import struct

import pytest
from PIL import Image, ImageFile

from melora.media.avatar_key import (
    AVATAR_FILE_KEY_PATTERN,
    is_valid_avatar_file_key,
    new_avatar_file_key,
)
from melora.media.image_decode import (
    AVATAR_MAX_BYTES,
    AVATAR_SIDE,
    AvatarRejected,
    AvatarRejection,
    process_avatar_sync,
)


def _encode(image: Image.Image, image_format: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=image_format, **options)
    return buffer.getvalue()


def _opened(content: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(content))
    image.load()
    return image


def _rejection(content: bytes) -> AvatarRejection:
    with pytest.raises(AvatarRejected) as caught:
        process_avatar_sync(content)
    return caught.value.rejection


def test_los_codigos_de_rechazo_son_los_del_contrato_http() -> None:
    assert AvatarRejection.TOO_LARGE.value == "users.avatar_too_large"
    assert AvatarRejection.UNSUPPORTED.value == "users.avatar_unsupported"
    assert AvatarRejection.TOO_MANY_PIXELS.value == "users.avatar_too_many_pixels"


def test_un_png_se_procesa_por_su_contenido_aunque_se_declare_jpeg() -> None:
    # La funcion no recibe tipo declarado: lo unico que cuenta son los bytes.
    png = _encode(Image.new("RGB", (40, 40), (10, 200, 10)), "PNG")
    result = process_avatar_sync(png)
    assert result.content_type == "image/jpeg"
    assert _opened(result.content).format == "JPEG"


def test_un_jpeg_con_nombre_de_png_se_procesa_por_su_contenido() -> None:
    jpeg = _encode(Image.new("RGB", (40, 40), (10, 200, 10)), "JPEG")
    result = process_avatar_sync(jpeg)
    assert _opened(result.content).format == "JPEG"


@pytest.mark.parametrize(
    "image_format,options",
    [
        ("GIF", {}),
        ("WEBP", {}),
        ("BMP", {}),
        ("TIFF", {}),
    ],
)
def test_otros_formatos_son_no_soportados(image_format: str, options: dict[str, object]) -> None:
    content = _encode(Image.new("RGB", (20, 20), (1, 2, 3)), image_format, **options)
    assert _rejection(content) is AvatarRejection.UNSUPPORTED


def test_un_gif_animado_y_un_tiff_de_varias_paginas_son_no_soportados() -> None:
    frames = [Image.new("RGB", (20, 20), (value, 0, 0)) for value in (0, 100, 200)]
    gif = _encode(frames[0], "GIF", save_all=True, append_images=frames[1:])
    tiff = _encode(frames[0], "TIFF", save_all=True, append_images=frames[1:])
    assert _rejection(gif) is AvatarRejection.UNSUPPORTED
    assert _rejection(tiff) is AvatarRejection.UNSUPPORTED


def test_un_apng_es_no_soportado() -> None:
    frames = [Image.new("RGB", (20, 20), (value, 0, 0)) for value in (0, 100, 200)]
    apng = _encode(frames[0], "PNG", save_all=True, append_images=frames[1:])
    assert Image.open(io.BytesIO(apng)).n_frames == 3  # la prueba es de verdad un APNG
    assert _rejection(apng) is AvatarRejection.UNSUPPORTED


@pytest.mark.parametrize("garbage", [b"", b"not an image", b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, b"\xff\xd8\xff"])
def test_basura_y_ficheros_truncados_son_no_soportados(garbage: bytes) -> None:
    assert _rejection(garbage) is AvatarRejection.UNSUPPORTED


def test_un_png_truncado_en_los_datos_es_no_soportado() -> None:
    noisy = Image.effect_noise((200, 200), 80).convert("RGB")
    png = _encode(noisy, "PNG")
    assert _rejection(png[: len(png) // 2]) is AvatarRejection.UNSUPPORTED


def test_una_bomba_de_descompresion_se_rechaza_sin_llamar_a_load(monkeypatch: pytest.MonkeyPatch) -> None:
    # 8000x6000 = 48 MP > 40 MP, en 1 bit: pesa pocos KB.
    bomb = _encode(Image.new("1", (8000, 6000), 0), "PNG")
    assert len(bomb) < AVATAR_MAX_BYTES
    calls: list[str] = []

    def spy_image_load(self: Image.Image) -> None:
        calls.append("Image.load")
        raise AssertionError("load() llamado antes del tope de pixeles")

    def spy_file_load(self: ImageFile.ImageFile) -> None:
        calls.append("ImageFile.load")
        raise AssertionError("load() llamado antes del tope de pixeles")

    monkeypatch.setattr(Image.Image, "load", spy_image_load)
    monkeypatch.setattr(ImageFile.ImageFile, "load", spy_file_load)
    assert _rejection(bomb) is AvatarRejection.TOO_MANY_PIXELS
    assert calls == []


def test_un_jpeg_de_muchos_megapixeles_tambien_se_rechaza_por_la_cabecera() -> None:
    jpeg = _encode(Image.new("L", (9000, 5000), 7), "JPEG")
    assert _rejection(jpeg) is AvatarRejection.TOO_MANY_PIXELS


def test_una_foto_de_movil_de_12_megapixeles_se_acepta() -> None:
    # El tope global de Pillow (4 MP) no debe aplicarse al avatar.
    photo = _encode(Image.new("RGB", (4000, 3000), (30, 60, 90)), "JPEG")
    result = process_avatar_sync(photo)
    assert (result.width, result.height) == (AVATAR_SIDE, AVATAR_SIDE)


def test_mas_de_2_mb_es_demasiado_grande() -> None:
    assert _rejection(b"\xff\xd8\xff" + b"\x00" * AVATAR_MAX_BYTES) is AvatarRejection.TOO_LARGE


def test_jpeg_con_orientacion_6_sale_derecho_y_sin_exif_ni_gps() -> None:
    # Guardado 60x30: izquierda roja, derecha azul. Orientacion 6 = girar 90 grados a la derecha, asi que
    # visto derecho queda el rojo arriba y el azul abajo.
    stored = Image.new("RGB", (60, 30), (255, 0, 0))
    stored.paste((0, 0, 255), (30, 0, 60, 30))
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "SecretCameraMaker"
    exif.get_ifd(0x8825).update({1: "N", 2: (40.0, 26.0, 46.0), 3: "W", 4: (79.0, 58.0, 56.0)})
    source = _encode(stored, "JPEG", exif=exif, quality=95)
    assert b"SecretCameraMaker" in source  # el origen si lleva metadatos

    result = process_avatar_sync(source)
    output = _opened(result.content)

    assert (result.width, result.height) == (30, 30)
    top = output.convert("RGB").getpixel((15, 3))
    bottom = output.convert("RGB").getpixel((15, 26))
    assert isinstance(top, tuple) and top[0] > 200 and top[2] < 60
    assert isinstance(bottom, tuple) and bottom[2] > 200 and bottom[0] < 60
    assert len(output.getexif()) == 0
    assert b"Exif" not in result.content
    assert b"SecretCameraMaker" not in result.content
    assert "icc_profile" not in output.info


def _spy_on_load(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def spy(self: Image.Image) -> None:
        calls.append("load")
        raise AssertionError("load() llamado antes de los topes de cabecera")

    monkeypatch.setattr(Image.Image, "load", spy)
    monkeypatch.setattr(ImageFile.ImageFile, "load", spy)
    return calls


def _png_chunk_types(content: bytes) -> list[bytes]:
    types: list[bytes] = []
    position = 8
    while position < len(content):
        length = int.from_bytes(content[position : position + 4], "big")
        types.append(content[position + 4 : position + 8])
        position += 12 + length
    return types


def test_un_png_real_de_lado_menor_mayor_de_2000_px_se_acepta_y_sale_de_512() -> None:
    # F1: `crop` sobre la imagen completa aplicaba el tope global de 4 MP al recorte (2200x2200 = 4,84 MP
    # aqui) y daba un 422 falso. No puede ser cuadrada: `crop` de la imagen entera es una copia sin comprobar.
    source = _encode(Image.new("RGB", (2600, 2200), (40, 80, 120)), "PNG")
    result = process_avatar_sync(source)
    assert (result.width, result.height) == (512, 512)
    assert _opened(result.content).size == (512, 512)


def test_un_png_de_mas_de_16_megapixeles_se_rechaza_sin_llamar_a_load(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _encode(Image.new("1", (4100, 4100), 0), "PNG")  # 16,8 MP, pesa pocos KB
    calls = _spy_on_load(monkeypatch)
    assert _rejection(source) is AvatarRejection.TOO_MANY_PIXELS
    assert calls == []


def test_un_jpeg_progresivo_de_mas_de_8_megapixeles_se_rechaza_antes_de_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # H1: libjpeg guarda todos los coeficientes a resolucion completa aunque haya `draft`.
    progressive = _encode(Image.new("L", (3200, 2600), 7), "JPEG", progressive=True)  # 8,32 MP
    baseline = _encode(Image.new("L", (3200, 2600), 7), "JPEG")
    assert process_avatar_sync(baseline).width == AVATAR_SIDE  # el mismo tamano en base si cabe
    calls = _spy_on_load(monkeypatch)
    assert _rejection(progressive) is AvatarRejection.TOO_MANY_PIXELS
    assert calls == []


def test_un_jpeg_progresivo_de_menos_de_8_megapixeles_se_acepta() -> None:
    progressive = _encode(Image.new("RGB", (2800, 2800), (10, 20, 30)), "JPEG", progressive=True)  # 7,84 MP
    result = process_avatar_sync(progressive)
    assert (result.width, result.height) == (AVATAR_SIDE, AVATAR_SIDE)


def _jpeg_segment(marker: int, payload: bytes) -> bytes:
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def _baseline_jpeg(width: int, height: int, *, scan_components: int, frame_components: int = 3) -> bytes:
    """JPEG baseline minimo, escrito a mano porque Pillow no sabe escribir uno no entrelazado.

    Tablas Huffman de un solo simbolo: cada bloque es el codigo "00" (DC categoria 0 + EOB), asi que un
    scan de 20 MP pesa ~78 KB. `scan_components` < `frame_components` da scans no entrelazados (`Ns < Nf`).
    """
    blocks = ((width + 7) // 8) * ((height + 7) // 8)
    scan_data = b"\x00" * (blocks * 2 // 8) + (b"\x3f" if (blocks * 2) % 8 else b"")
    frame = struct.pack(">BHHB", 8, height, width, frame_components) + b"".join(
        bytes([component, 0x11, 0]) for component in range(1, frame_components + 1)
    )
    content = b"\xff\xd8" + _jpeg_segment(0xDB, b"\x00" + bytes([1] * 64)) + _jpeg_segment(0xC0, frame)
    content += _jpeg_segment(0xC4, b"\x00" + bytes([1] + [0] * 15) + b"\x00")
    content += _jpeg_segment(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\x00")
    scans = [list(range(1, frame_components + 1))] if scan_components == frame_components else [
        [component] for component in range(1, frame_components + 1)
    ]
    for components in scans:
        header = bytes([len(components)]) + b"".join(bytes([component, 0x00]) for component in components)
        content += _jpeg_segment(0xDA, header + bytes([0, 63, 0]))
        content += scan_data * len(components)
    return content + b"\xff\xd9"


def test_un_jpeg_baseline_no_entrelazado_de_mas_de_8_megapixeles_se_rechaza_antes_de_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Auditoria S3 (fix D): con `Ns < Nf` libjpeg tambien guarda los coeficientes a resolucion completa
    # (medido: +120 MiB a 20 MP). Pillow se detiene en el primer SOS y no lo expone.
    source = _baseline_jpeg(5000, 4000, scan_components=1)  # 20 MP, pesa ~235 KB
    calls = _spy_on_load(monkeypatch)
    assert _rejection(source) is AvatarRejection.TOO_MANY_PIXELS
    assert calls == []


def test_un_jpeg_baseline_no_entrelazado_de_menos_de_8_megapixeles_se_acepta() -> None:
    result = process_avatar_sync(_baseline_jpeg(2800, 2800, scan_components=1))
    assert (result.width, result.height) == (AVATAR_SIDE, AVATAR_SIDE)


def _with_stray_byte(content: bytes) -> bytes:
    """Un byte suelto entre dos marcadores: libjpeg lo salta con un aviso, el analisis de marcadores no."""
    stray_at = content.index(b"\xff\xc0")
    return content[:stray_at] + b"\x00" + content[stray_at:]


def test_un_jpeg_pequeno_con_un_byte_suelto_entre_marcadores_se_acepta() -> None:
    source = _with_stray_byte(_baseline_jpeg(1000, 1000, scan_components=3))  # 1 MP
    with Image.open(io.BytesIO(source)) as image:  # libjpeg lo tolera de verdad
        image.load()
    result = process_avatar_sync(source)
    assert (result.width, result.height) == (AVATAR_SIDE, AVATAR_SIDE)


def test_el_mismo_byte_suelto_en_un_jpeg_de_mas_de_8_megapixeles_es_no_soportado() -> None:
    assert _rejection(_with_stray_byte(_baseline_jpeg(5000, 4000, scan_components=3))) is AvatarRejection.UNSUPPORTED


def test_el_mismo_jpeg_entrelazado_de_20_megapixeles_se_acepta() -> None:
    result = process_avatar_sync(_baseline_jpeg(5000, 4000, scan_components=3))
    assert (result.width, result.height) == (AVATAR_SIDE, AVATAR_SIDE)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c[:2] + b"\xff\xdb\x00\x01",  # longitud menor que 2
        lambda c: c[:2] + b"\xff\xdb\xff\xff" + b"\x00" * 8,  # longitud mayor que el buffer
        lambda c: c[:2] + b"\xff\xd9",  # EOI antes de SOS
        lambda c: c[:2] + b"\x00\x00\x00",  # no es un marcador
        lambda c: c[:2] + b"\xff",  # truncado
        lambda c: c[:2] + b"\xff\xda\x00\x03\x01",  # SOS sin SOF
        lambda c: c[:2] + b"\xff\xfe\x00\x02" * 300,  # mas marcadores que el tope
    ],
)
def test_un_flujo_de_marcadores_jpeg_malformado_es_no_soportado(mutate) -> None:  # type: ignore[no-untyped-def]
    from melora.media.image_decode import _jpeg_has_multiple_scans

    source = mutate(_baseline_jpeg(64, 64, scan_components=3))
    with pytest.raises(AvatarRejected) as caught:
        _jpeg_has_multiple_scans(source)
    assert caught.value.rejection is AvatarRejection.UNSUPPORTED


def test_el_analisis_de_marcadores_distingue_entrelazado_de_no_entrelazado() -> None:
    from melora.media.image_decode import _jpeg_has_multiple_scans

    assert _jpeg_has_multiple_scans(_baseline_jpeg(64, 64, scan_components=1)) is True
    assert _jpeg_has_multiple_scans(_baseline_jpeg(64, 64, scan_components=3)) is False
    progressive = _encode(Image.new("RGB", (64, 64), (1, 2, 3)), "JPEG", progressive=True)
    assert _jpeg_has_multiple_scans(progressive) is True


def _two_tone_rgba(width: int, height: int) -> Image.Image:
    # Visto el cuadrado central (lado = height): mitad izquierda roja opaca, mitad derecha azul con alfa 100.
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    middle = width // 2
    image.paste((255, 0, 0, 255), (middle - height // 2, 0, middle, height))
    image.paste((0, 0, 255, 100), (middle, 0, middle + height // 2, height))
    return image


def test_un_png_rgba_grande_sale_de_512_centrado_y_con_su_alfa() -> None:
    result = process_avatar_sync(_encode(_two_tone_rgba(3000, 2000), "PNG"))
    output = _opened(result.content)
    assert output.format == "PNG" and output.mode == "RGBA" and output.size == (512, 512)
    left, right = output.getpixel((128, 256)), output.getpixel((384, 256))
    assert isinstance(left, tuple) and left[0] > 250 and left[2] < 5 and left[3] == 255
    assert isinstance(right, tuple) and right[2] > 250 and right[0] < 5 and abs(right[3] - 100) <= 2


def test_una_imagen_grande_pasa_por_reduce_y_una_pequena_no(monkeypatch: pytest.MonkeyPatch) -> None:
    original = Image.Image.reduce
    factors: list[object] = []

    def spy(self: Image.Image, factor: object, box: object = None) -> Image.Image:
        factors.append(factor)
        return original(self, factor, box)  # type: ignore[arg-type]

    monkeypatch.setattr(Image.Image, "reduce", spy)
    process_avatar_sync(_encode(_two_tone_rgba(3000, 2000), "PNG"))
    assert factors and set(factors) <= {3, (3, 3)}  # 2000 // 512; RGBA se reenvia como tupla
    factors.clear()
    process_avatar_sync(_encode(_two_tone_rgba(900, 600), "PNG"))  # 600 // 512 = 1: no hace falta
    assert factors == []


def test_una_proporcion_extrema_se_rechaza_antes_de_load(monkeypatch: pytest.MonkeyPatch) -> None:
    # F2: `draft` reduce por el lado menor, asi que 12500x100 no se reduciria nada.
    jpeg = _encode(Image.new("L", (12500, 100), 7), "JPEG")
    png = _encode(Image.new("1", (100, 3000), 0), "PNG")
    calls = _spy_on_load(monkeypatch)
    assert _rejection(jpeg) is AvatarRejection.TOO_MANY_PIXELS
    assert _rejection(png) is AvatarRejection.TOO_MANY_PIXELS
    assert calls == []


def test_una_proporcion_de_4_a_1_se_acepta() -> None:
    result = process_avatar_sync(_encode(Image.new("RGB", (2000, 500), (9, 9, 9)), "JPEG"))
    assert (result.width, result.height) == (500, 500)


def test_cabeceras_y_ficheros_truncados_nunca_dan_otra_excepcion() -> None:
    # F3: sin `Image.open`, `struct.error`/`IndexError` de los constructores de plugin escapaban como 500.
    noisy = Image.effect_noise((120, 120), 80).convert("RGB")
    samples = [_encode(noisy, "JPEG"), _encode(noisy, "PNG"), b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xdb\x00"]
    for sample in samples:
        for cut in [*range(3, 40), len(sample) // 3, len(sample) // 2, len(sample) - 1]:
            try:
                process_avatar_sync(sample[:cut])
            except AvatarRejected as rejected:
                assert rejected.rejection is AvatarRejection.UNSUPPORTED


def test_una_cabecera_jpeg_corta_es_no_soportada() -> None:
    assert _rejection(b"\xff\xd8\xff\xe0") is AvatarRejection.UNSUPPORTED


@pytest.mark.parametrize("error", [struct.error("x"), IndexError("x"), KeyError("x")])
def test_los_errores_de_parseo_de_los_plugins_son_no_soportados(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    # En Pillow 13 `ImageFile.__init__` ya traduce estos errores del constructor a `SyntaxError` (medido con
    # fuzzing: ninguno escapa), asi que se simulan en `load()` para fijar que no llegan como 500.
    def failing_load(self: ImageFile.ImageFile) -> None:
        raise error

    monkeypatch.setattr(ImageFile.ImageFile, "load", failing_load)
    source = _encode(Image.new("RGB", (40, 40), (1, 2, 3)), "PNG")
    assert _rejection(source) is AvatarRejection.UNSUPPORTED


def test_el_icc_de_un_png_transparente_no_pasa_a_la_salida() -> None:
    # F4: `info["icc_profile"]` viajaba por convert/resize y `save` lo escribia como iCCP.
    image = Image.new("RGBA", (40, 40), (1, 2, 3, 100))
    source = _encode(image, "PNG", icc_profile=b"icc-hostil-" * 50)
    assert b"iCCP" in _png_chunk_types(source)
    result = process_avatar_sync(source)
    assert result.content_type == "image/png"
    assert b"iCCP" not in _png_chunk_types(result.content)
    assert b"icc-hostil-" not in result.content
    assert "icc_profile" not in _opened(result.content).info


def test_el_icc_del_origen_no_pasa_a_la_salida() -> None:
    source = _encode(Image.new("RGB", (40, 40), (5, 5, 5)), "JPEG", icc_profile=b"icc-with-text-" * 20)
    result = process_avatar_sync(source)
    assert b"icc-with-text-" not in result.content
    assert b"ICC_PROFILE" not in result.content


def test_los_campos_de_texto_de_un_png_no_pasan_a_la_salida() -> None:
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Comment", "texto-secreto-en-png")
    source = _encode(Image.new("RGBA", (40, 40), (1, 2, 3, 100)), "PNG", pnginfo=info)
    result = process_avatar_sync(source)
    assert result.content_type == "image/png"
    assert b"texto-secreto-en-png" not in result.content


def test_una_imagen_no_cuadrada_grande_sale_cuadrada_de_512() -> None:
    wide = _encode(Image.new("RGB", (1600, 900), (9, 9, 9)), "JPEG")
    tall = _encode(Image.new("RGB", (700, 1500), (9, 9, 9)), "PNG")
    for source in (wide, tall):
        result = process_avatar_sync(source)
        assert (result.width, result.height) == (512, 512)
        assert _opened(result.content).size == (512, 512)


def test_una_imagen_menor_de_512_se_recorta_cuadrada_pero_no_se_amplia() -> None:
    result = process_avatar_sync(_encode(Image.new("RGB", (300, 200), (9, 9, 9)), "JPEG"))
    assert (result.width, result.height) == (200, 200)
    assert _opened(result.content).size == (200, 200)


def test_el_recorte_es_el_centro() -> None:
    # 90x30: tres bandas de 30 (roja, verde, azul). El centro cuadrado es la banda verde.
    wide = Image.new("RGB", (90, 30), (255, 0, 0))
    wide.paste((0, 255, 0), (30, 0, 60, 30))
    wide.paste((0, 0, 255), (60, 0, 90, 30))
    result = process_avatar_sync(_encode(wide, "PNG"))
    pixel = _opened(result.content).convert("RGB").getpixel((15, 15))
    assert isinstance(pixel, tuple) and pixel[1] > 200 and pixel[0] < 60 and pixel[2] < 60


def test_png_con_transparencia_real_sigue_siendo_png_y_conserva_el_alfa() -> None:
    image = Image.new("RGBA", (64, 64), (255, 0, 0, 255))
    image.putpixel((0, 0), (255, 0, 0, 0))
    result = process_avatar_sync(_encode(image, "PNG"))
    assert result.content_type == "image/png"
    output = _opened(result.content)
    assert output.format == "PNG" and output.mode == "RGBA"
    assert output.getpixel((0, 0))[3] == 0


def test_png_rgba_completamente_opaco_sale_jpeg() -> None:
    result = process_avatar_sync(_encode(Image.new("RGBA", (64, 64), (1, 2, 3, 255)), "PNG"))
    assert result.content_type == "image/jpeg"


def test_png_opaco_sale_jpeg() -> None:
    result = process_avatar_sync(_encode(Image.new("RGB", (64, 64), (1, 2, 3)), "PNG"))
    assert result.content_type == "image/jpeg"
    assert _opened(result.content).format == "JPEG"


@pytest.mark.parametrize("side", [600, 1100])
def test_png_rgb_con_color_clave_sigue_siendo_png_con_alfa_tambien_por_franjas(side: int) -> None:
    # Fix D: el reductor por franjas (lado >= 1024) construia el lienzo con `Image.new`, sin `info`, y perdia
    # la clave tRNS: salia JPEG. A 600 px no pasa por el reductor y ya funcionaba.
    key = (0, 255, 0)
    image = Image.new("RGB", (side, side), (200, 30, 30))
    image.paste(key, (0, 0, side // 2, side))  # mitad izquierda = color clave
    result = process_avatar_sync(_encode(image, "PNG", transparency=key))
    assert result.content_type == "image/png"
    output = _opened(result.content)
    assert output.mode == "RGBA"
    assert output.getpixel((10, 256))[3] == 0
    assert output.getpixel((500, 256))[3] == 255


def test_png_de_paleta_con_transparencia_sigue_siendo_png() -> None:
    palette = Image.new("P", (32, 32), 0)
    palette.putpalette([255, 0, 0, 0, 255, 0] + [0] * 250 * 3)
    source = _encode(palette, "PNG", transparency=0)
    assert process_avatar_sync(source).content_type == "image/png"


def test_file_key_generada_es_valida_y_aleatoria() -> None:
    first, second = new_avatar_file_key(), new_avatar_file_key()
    assert is_valid_avatar_file_key(first)
    assert first != second
    assert len(first) == 32


@pytest.mark.parametrize(
    "candidate",
    [
        "../x",
        "../" + "a" * 29,
        "a" * 31,
        "a" * 33,
        "A" * 32,
        "g" * 32,
        "a" * 31 + "/",
        "a" * 32 + "\n",
        "a" * 30 + "..",
        "",
        "a" * 16 + "\\" + "a" * 15,
        "a" * 31 + "١",
    ],
)
def test_file_key_hostil_se_rechaza(candidate: str) -> None:
    assert not is_valid_avatar_file_key(candidate)


def test_el_patron_exportado_es_el_que_valida() -> None:
    assert AVATAR_FILE_KEY_PATTERN == r"^[0-9a-f]{32}$"
