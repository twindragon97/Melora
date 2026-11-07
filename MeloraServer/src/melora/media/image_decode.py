"""Decodificador seguro de imagenes y su BlurHash (m27-artwork §1.4, S4a).

Unico modulo, con `image_cpu`, que importa Pillow. Las imagenes llegan de un
tercero y se decodifican en el proceso de la API ([DA-7]), asi que cada defensa
es una condicion de la auditoria M4:
- `formats=` limita los decodificadores que Pillow puede cargar;
- la cabecera se comprueba (tope de pixeles y de lado) antes de `load()`;
- una bomba declarada falla en `Image.open`, porque el aviso de Pillow es error;
- nada animado ni de varias paginas;
- el formato detectado debe coincidir con el `Content-Type`, y la extension del
  original sale del detectado, nunca del `Content-Type` ni de la URL (L5).

El resultado no lleva metadatos de la imagen: ningun EXIF puede pasar a un
derivado. Todo el trabajo de Pillow va por `ImageCpu`.
"""

from __future__ import annotations

import io
import struct
import warnings
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from PIL import Image, ImageFile, JpegImagePlugin, PngImagePlugin

from melora.media.blurhash import BLURHASH_SIZE, encode_blurhash
from melora.media.image_cpu import ImageCpu
from melora.media.image_fetch import COVER_MAX_BYTES, THUMBNAIL_MAX_BYTES, ImageKind

MAX_IMAGE_PIXELS: Final = 4_000_000
COVER_MAX_SIDE: Final = 2000
DERIVATIVE_QUALITY: Final = 82
THUMBNAIL_MAX_SIDE: Final = 128
AVATAR_MAX_BYTES: Final = 2 * 1024 * 1024
# Topes del avatar, medidos en la cabecera antes de `load()` (auditoria S3: F1/F2). El PNG no tiene `draft`,
# asi que se materializa entero y su tope es menor que el del JPEG, que baja la escala al leer.
# Memoria por tramite (medida, RSS pico; ver M24a-1b fix A): PNG RGBA de 16 MP = 64 MiB descodificado y el
# reductor por franjas (`_reduce_square`) no lo copia, asi que el pico ronda 1x lo descodificado y no 2x;
# con 4 ranuras de `ImageCpu` son ~256 MiB como mucho. Un JPEG progresivo guarda todos los coeficientes
# a resolucion completa aunque haya `draft`, por eso tiene un tope propio menor.
AVATAR_MAX_PIXELS_PNG: Final = 16_000_000
AVATAR_MAX_PIXELS_JPEG: Final = 24_000_000
AVATAR_MAX_PIXELS_JPEG_PROGRESSIVE: Final = 8_000_000
_REDUCE_STRIP_PIXELS: Final = 1_000_000  # bajo el tope de 4 MP de `crop`; acota la copia premultiplicada
_REDUCIBLE_MODES: Final = frozenset({"L", "LA", "RGB", "RGBA"})
AVATAR_MAX_ASPECT: Final = 4  # lado mayor / lado menor: `draft` solo reduce por el lado menor
AVATAR_MAX_SIDE: Final = 12_000
AVATAR_SIDE: Final = 512
_EXIF_ORIENTATION_TAG: Final = 0x0112
_TRANSPOSE_BY_ORIENTATION: Final = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
_JPEG_MAX_MARKERS: Final = 256
_JPEG_BASELINE_SOF_MARKERS: Final = frozenset({0xC0, 0xC1})
_JPEG_SOF_MARKERS: Final = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE: Final = b"\xff\xd8\xff"

_ALLOWED_FORMATS: Final = ["JPEG", "PNG", "WEBP"]
_EXTENSION_BY_FORMAT: Final = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
_FORMAT_BY_CONTENT_TYPE: Final = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}
_MAX_BYTES_BY_KIND: Final = {"thumbnail": THUMBNAIL_MAX_BYTES, "cover": COVER_MAX_BYTES}
_MAX_SIDE_BY_KIND: Final = {"thumbnail": THUMBNAIL_MAX_SIDE, "cover": COVER_MAX_SIDE}

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


class ImageDecodeError(Exception):
    """Imagen rechazada. `reason` es estable; el mensaje no lleva datos de la imagen."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class DecodedArtwork:
    image_format: str
    extension: str
    width: int
    height: int
    blurhash: str


async def decode_artwork(
    image_cpu: ImageCpu, content: bytes, content_type: str, kind: ImageKind
) -> DecodedArtwork:
    return await image_cpu.run(_decode_artwork_sync, content, content_type, kind)


def _refuse_bomb_warnings() -> None:
    # El filtro es global al proceso, y se reafirma en cada llamada porque
    # `-W`, pytest o cualquier biblioteca pueden reescribirlo despues del import.
    # `warnings.catch_warnings` no sirve: no es seguro entre hilos y `image_cpu`
    # tiene cuatro. `filterwarnings` es idempotente: sustituye la entrada igual.
    warnings.filterwarnings("error", category=Image.DecompressionBombWarning)


def _decode_artwork_sync(content: bytes, content_type: str, kind: ImageKind) -> DecodedArtwork:
    _refuse_bomb_warnings()
    if len(content) > _MAX_BYTES_BY_KIND[kind]:
        raise ImageDecodeError("too_many_bytes")
    declared_format = _FORMAT_BY_CONTENT_TYPE.get(content_type.split(";", 1)[0].strip().lower())
    try:
        with Image.open(io.BytesIO(content), formats=_ALLOWED_FORMATS) as image:
            detected_format = image.format
            if detected_format not in _EXTENSION_BY_FORMAT:
                raise ImageDecodeError("unsupported_format")
            if detected_format != declared_format:
                raise ImageDecodeError("content_type_mismatch")
            width, height = image.size
            if width * height > MAX_IMAGE_PIXELS or max(width, height) > _MAX_SIDE_BY_KIND[kind]:
                raise ImageDecodeError("dimensions_exceeded")
            if getattr(image, "n_frames", 1) > 1:
                raise ImageDecodeError("animated")
            image.load()
            rgb = _flatten_on_white(image).resize((BLURHASH_SIZE, BLURHASH_SIZE), Image.Resampling.BOX)
            return DecodedArtwork(
                image_format=detected_format,
                extension=_EXTENSION_BY_FORMAT[detected_format],
                width=width,
                height=height,
                blurhash=encode_blurhash(rgb.tobytes()),
            )
    except ImageDecodeError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ImageDecodeError("decompression_bomb") from error
    except Image.UnidentifiedImageError as error:
        raise ImageDecodeError("unsupported_format") from error
    except (OSError, SyntaxError, ValueError, EOFError) as error:
        raise ImageDecodeError("corrupt") from error


def render_derivative_sync(source: Path, max_px: int) -> bytes:
    """WebP del original con el lado mayor a `max_px` como mucho; **nunca se amplía**.

    Se rehace desde los píxeles (aplanados sobre blanco), así que ningún EXIF, perfil ICC
    ni XMP del original llega al derivado. Corre en un hilo de `image_cpu`.
    """
    _refuse_bomb_warnings()
    try:
        with Image.open(source, formats=_ALLOWED_FORMATS) as image:
            width, height = image.size
            if width * height > MAX_IMAGE_PIXELS or max(width, height) > COVER_MAX_SIDE:
                raise ImageDecodeError("dimensions_exceeded")
            image.load()
            rgb = _flatten_on_white(image)
        longest_side = max(rgb.size)
        if longest_side > max_px:
            scale = max_px / longest_side
            target = (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale)))
            rgb = rgb.resize(target, Image.Resampling.LANCZOS)
        rgb.info.clear()
        buffer = io.BytesIO()
        rgb.save(buffer, format="WEBP", quality=DERIVATIVE_QUALITY)
        return buffer.getvalue()
    except ImageDecodeError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ImageDecodeError("decompression_bomb") from error
    except Image.UnidentifiedImageError as error:
        raise ImageDecodeError("unsupported_format") from error
    except (OSError, SyntaxError, ValueError, EOFError) as error:
        raise ImageDecodeError("corrupt") from error


class AvatarRejection(StrEnum):
    """Por que se rechaza un avatar. El valor es el codigo de error HTTP estable (m24a-users §2.3)."""

    TOO_LARGE = "users.avatar_too_large"  # 413
    UNSUPPORTED = "users.avatar_unsupported"  # 415
    TOO_MANY_PIXELS = "users.avatar_too_many_pixels"  # 422


class AvatarRejected(Exception):
    """Avatar rechazado. El mensaje es solo el codigo: nunca lleva datos de la imagen."""

    def __init__(self, rejection: AvatarRejection) -> None:
        super().__init__(rejection.value)
        self.rejection = rejection


@dataclass(frozen=True, slots=True)
class ProcessedAvatar:
    content: bytes
    content_type: str
    width: int
    height: int


async def process_avatar(image_cpu: ImageCpu, content: bytes) -> ProcessedAvatar:
    return await image_cpu.run(process_avatar_sync, content)


def process_avatar_sync(content: bytes) -> ProcessedAvatar:
    """Avatar subido -> cuadrado reencodificado sin metadatos (m24a-users §2.3, B8). Corre en `image_cpu`.

    - El tipo sale de los **bytes** (firma PNG o JPEG); el `Content-Type` declarado no se mira.
    - Se abre la clase del plugin directamente y no `Image.open`: este comprueba el tope global de Pillow
      (4 MP, pensado para caratulas) y rechazaria fotos normales de movil. Los topes del avatar son los
      propios (pixeles por formato, lado y proporcion) y se miden en la cabecera, **antes** de `load()`.
    - Como `Image.open` no se usa, aqui se traducen las excepciones de los constructores de plugin
      (`struct.error`, `IndexError`, `KeyError`...) a `UNSUPPORTED`.
    - Recorta un cuadrado centrado y lo deja en `AVATAR_SIDE` con `resize(box=...)` (antes, si es grande, se
      reduce por franjas): `Image.crop` de la caja entera aplicaria el tope global de 4 MP a la caja.
      **No se amplia** una imagen menor. El giro EXIF se
      aplica al cuadrado pequeno ya reducido (el centro es el mismo girado o no), sin copiar la imagen grande.
    - La salida se rehace desde los pixeles y se vacia `info`: EXIF, GPS, XMP e ICC no llegan a ella.
    - PNG con transparencia real sigue siendo PNG `[PROPIO]`; el resto sale JPEG.
    """
    _refuse_bomb_warnings()
    if len(content) > AVATAR_MAX_BYTES:
        raise AvatarRejected(AvatarRejection.TOO_LARGE)
    if content.startswith(_PNG_SIGNATURE):
        plugin_class: type[ImageFile.ImageFile] = PngImagePlugin.PngImageFile
        max_pixels = AVATAR_MAX_PIXELS_PNG
    elif content.startswith(_JPEG_SIGNATURE):
        plugin_class = JpegImagePlugin.JpegImageFile
        max_pixels = AVATAR_MAX_PIXELS_JPEG
    else:
        raise AvatarRejected(AvatarRejection.UNSUPPORTED)
    try:
        with plugin_class(io.BytesIO(content)) as image:
            if getattr(image, "n_frames", 1) > 1:
                raise AvatarRejected(AvatarRejection.UNSUPPORTED)
            width, height = image.size
            shortest, longest = min(width, height), max(width, height)
            if shortest <= 0:
                raise AvatarRejected(AvatarRejection.UNSUPPORTED)
            if (
                width * height > max_pixels
                or longest > AVATAR_MAX_SIDE
                or longest > AVATAR_MAX_ASPECT * shortest
            ):
                raise AvatarRejected(AvatarRejection.TOO_MANY_PIXELS)
            if isinstance(image, JpegImagePlugin.JpegImageFile):
                # El analisis de marcadores solo corre cuando puede cambiar la decision: por debajo del tope el
                # buffer de coeficientes ya esta acotado, y un JPEG pequeno algo mal formado que libjpeg tolera
                # (bytes sueltos entre marcadores) no debe rechazarse. Por encima, un fallo de analisis cierra.
                if width * height > AVATAR_MAX_PIXELS_JPEG_PROGRESSIVE and (
                    image.info.get("progressive")
                    or image.info.get("progression")
                    or _jpeg_has_multiple_scans(content)
                ):
                    raise AvatarRejected(AvatarRejection.TOO_MANY_PIXELS)
                # El decodificador baja la escala al leer (1/2, 1/4, 1/8) sin quedar por debajo de
                # `AVATAR_SIDE` en ningun lado; con la proporcion acotada, una foto grande no se materializa entera.
                image.draft("RGB", (AVATAR_SIDE, AVATAR_SIDE))
            image.load()
            orientation = image.getexif().get(_EXIF_ORIENTATION_TAG)
            return _encode_avatar(_square_avatar(image, orientation))
    except AvatarRejected:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise AvatarRejected(AvatarRejection.TOO_MANY_PIXELS) from error
    except (OSError, SyntaxError, ValueError, EOFError, TypeError, struct.error, IndexError, KeyError) as error:
        raise AvatarRejected(AvatarRejection.UNSUPPORTED) from error


def _jpeg_has_multiple_scans(content: bytes) -> bool:
    """`True` si libjpeg guardara los coeficientes de toda la imagen a resolucion completa (ignora `draft`).

    Pasa con un SOF no baseline (progresivo) y tambien con un baseline cuyo primer scan lleva menos
    componentes que el SOF (`Ns < Nf`, no entrelazado): Pillow para en el primer SOS y no expone `Ns`, asi que
    se leen aqui los marcadores. El bucle esta acotado y cada longitud se comprueba contra el buffer; lo mal
    formado es `UNSUPPORTED`.
    """
    total = len(content)
    position = 2  # tras SOI (la firma ya se comprobo)
    component_count: int | None = None
    is_progressive = False
    for _ in range(_JPEG_MAX_MARKERS):
        while position < total and content[position] == 0xFF and position + 1 < total and content[position + 1] == 0xFF:
            position += 1  # relleno 0xFF antes de un marcador
        if position + 2 > total or content[position] != 0xFF:
            raise AvatarRejected(AvatarRejection.UNSUPPORTED)
        marker = content[position + 1]
        position += 2
        if marker == 0xD9 or marker == 0x00:  # EOI antes de SOS, o 0xFF00 fuera de datos de scan
            raise AvatarRejected(AvatarRejection.UNSUPPORTED)
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # TEM, RSTn, SOI: sin longitud
            continue
        if position + 2 > total:
            raise AvatarRejected(AvatarRejection.UNSUPPORTED)
        (length,) = struct.unpack_from(">H", content, position)
        if length < 2 or position + length > total:
            raise AvatarRejected(AvatarRejection.UNSUPPORTED)
        body = content[position + 2 : position + length]
        position += length
        if marker in _JPEG_SOF_MARKERS:
            if component_count is not None or len(body) < 6:
                raise AvatarRejected(AvatarRejection.UNSUPPORTED)
            component_count = body[5]
            is_progressive = marker not in _JPEG_BASELINE_SOF_MARKERS
        elif marker == 0xDA:  # SOS: el primero decide
            if component_count is None or not body:
                raise AvatarRejected(AvatarRejection.UNSUPPORTED)
            return is_progressive or body[0] < component_count
    raise AvatarRejected(AvatarRejection.UNSUPPORTED)


def _square_avatar(image: Image.Image, orientation: object) -> Image.Image:
    """Cuadrado centrado de `image`, a `AVATAR_SIDE` como mucho, ya girado segun `orientation` (EXIF)."""
    side = min(image.size)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    target = min(side, AVATAR_SIDE)
    factor = side // AVATAR_SIDE
    if factor >= 2 and image.mode in _REDUCIBLE_MODES:
        # `resize` de RGBA/LA premultiplica una copia de TODA la imagen; `reduce` por franjas la acota (fix A).
        source = _reduce_square(image, left, top, side, factor)
        box = (0, 0, source.width, source.height)
    else:
        # `resize(box=...)` recorta mientras reduce; el `crop` de una caja de mas de 4 MP pasaria por el tope
        # global de Pillow (F1; Pillow mide la caja recortada, no la imagen entera).
        source, box = image, (left, top, left + side, top + side)
    square = source.resize((target, target), Image.Resampling.LANCZOS, box=box)
    transpose = _TRANSPOSE_BY_ORIENTATION.get(orientation) if isinstance(orientation, int) else None
    return square.transpose(transpose) if transpose is not None else square


def _reduce_square(image: Image.Image, left: int, top: int, side: int, factor: int) -> Image.Image:
    """Reduce `factor` veces el cuadrado de `image` por franjas; el resultado mide >= `AVATAR_SIDE`.

    `Image.reduce` de RGBA/LA convierte a premultiplicado la imagen *entera* (y `box` no lo evita), asi que
    se reduce por franjas de altura multiplo de `factor`: la copia premultiplicada es de una franja.
    """
    reduced_side = -(-side // factor)
    # Un PNG RGB/L con color clave (tRNS) lleva la transparencia en `info`, que el lienzo nuevo no hereda:
    # cada franja se pasa a RGBA (la conversion aplica la clave) y el lienzo es RGBA; la memoria sigue
    # acotada a una franja.
    has_color_key = image.mode in ("RGB", "L") and "transparency" in image.info
    output = Image.new("RGBA" if has_color_key else image.mode, (reduced_side, reduced_side))
    strip_height = factor * max(1, _REDUCE_STRIP_PIXELS // (side * factor))
    for offset in range(0, side, strip_height):
        strip_end = min(offset + strip_height, side)
        strip = image.crop((left, top + offset, left + side, top + strip_end))
        if has_color_key:
            strip = strip.convert("RGBA")
        output.paste(strip.reduce(factor), (0, offset // factor))
    return output


def _encode_avatar(square: Image.Image) -> ProcessedAvatar:
    has_alpha_channel = square.mode in ("RGBA", "LA", "PA") or "transparency" in square.info
    rgba = square.convert("RGBA") if has_alpha_channel else None
    keeps_transparency = rgba is not None and rgba.getchannel("A").getextrema()[0] < 255
    buffer = io.BytesIO()
    if keeps_transparency and rgba is not None:
        # `convert` conserva `info`, incluido el `icc_profile` del iCCP subido: se vacia y, ademas, se
        # le dice a `save` que no escriba ninguno (F4).
        rgba.info.clear()
        rgba.save(buffer, format="PNG", optimize=True, icc_profile=None)
        content_type = "image/png"
        size = rgba.size
    else:
        rgb = square.convert("RGB")
        rgb.info.clear()
        rgb.save(buffer, format="JPEG", quality=DERIVATIVE_QUALITY, optimize=True, icc_profile=None)
        content_type = "image/jpeg"
        size = rgb.size
    return ProcessedAvatar(
        content=buffer.getvalue(), content_type=content_type, width=size[0], height=size[1]
    )


def _flatten_on_white(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(background, rgba).convert("RGB")
