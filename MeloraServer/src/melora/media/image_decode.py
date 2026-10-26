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
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PIL import Image

from melora.media.blurhash import BLURHASH_SIZE, encode_blurhash
from melora.media.image_cpu import ImageCpu
from melora.media.image_fetch import COVER_MAX_BYTES, THUMBNAIL_MAX_BYTES, ImageKind

MAX_IMAGE_PIXELS: Final = 4_000_000
COVER_MAX_SIDE: Final = 2000
DERIVATIVE_QUALITY: Final = 82
THUMBNAIL_MAX_SIDE: Final = 128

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


def _flatten_on_white(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(background, rgba).convert("RGB")
