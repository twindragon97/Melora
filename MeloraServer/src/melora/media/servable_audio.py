"""Lo necesario para servir los bytes de un asset (ADR-0008 §5.2).

Una sola fila de `audio_asset` lo contiene todo: ruta relativa, tamaño, datos
técnicos y hash. Se selecciona **solo** eso: `source_kind`, `source_ref`,
`acquired_at` y el solicitante son atribución (D-45) y no deben ni llegar a la
capa que arma la respuesta, para que no puedan filtrarse por descuido.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

#: ADR-0004 §3: `storage_ref` es relativo a `/data/media` (`audio/<sha>/...`).
DEFAULT_MEDIA_ROOT = Path("/data/media")

#: `container` es la extensión con la que se publicó (`acquisition/publication.py`),
#: no un tipo MIME. Conjunto cerrado: un contenedor que no está aquí no se sirve
#: con un tipo inventado ni con `application/octet-stream` (ADR-0008 §5.2).
_CONTENT_TYPE_BY_CONTAINER: dict[str, str] = {
    "webm": "audio/webm",
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "opus": "audio/ogg",
    "ogg": "audio/ogg",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
}

_SELECT_SERVABLE_SQL = text(
    "SELECT storage_ref, byte_size, container, codec, bitrate_bps, sample_rate_hz, "
    "channels, content_sha256, duration_ms_measured "
    "FROM audio_asset WHERE id = :asset_id AND state = 'available'"
)


@dataclass(frozen=True, slots=True)
class ServableAudio:
    storage_ref: str
    byte_size: int
    container: str
    codec: str
    bitrate_bps: int
    sample_rate_hz: int
    channels: int
    content_sha256: str
    duration_ms: int

    @property
    def content_type(self) -> str | None:
        """`None` si el contenedor no es uno de los que se saben servir."""
        return _CONTENT_TYPE_BY_CONTAINER.get(self.container)


class ServableAudioReader:
    """Lectura de solo lectura con el motor de `melora_app` (`SELECT` sobre medios)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def find_available(self, asset_id: UUID) -> ServableAudio | None:
        """El asset si existe y está `available`; `None` si no. No distingue los dos casos."""
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_SERVABLE_SQL, {"asset_id": asset_id})
                ).mappings().first()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer el asset: la base de datos no respondió."
            ) from exc
        if row is None:
            return None
        return ServableAudio(
            storage_ref=row["storage_ref"],
            byte_size=row["byte_size"],
            container=row["container"],
            codec=row["codec"],
            bitrate_bps=row["bitrate_bps"],
            sample_rate_hz=row["sample_rate_hz"],
            channels=row["channels"],
            content_sha256=row["content_sha256"],
            duration_ms=row["duration_ms_measured"],
        )


def resolve_storage_path(media_root: Path, storage_ref: str) -> Path | None:
    """La ruta real de `storage_ref` bajo `media_root`, o `None` si se sale de él.

    `storage_ref` viene de la base y la escribe el worker, así que no es entrada
    de usuario; aun así se comprueba, porque servir un fichero fuera de la raíz
    por una fila corrupta sería leer el disco del servidor.

    **La garantía de verdad es la comprobación final**: `resolve()` (que sigue
    enlaces simbólicos) seguido de `is_relative_to` sobre rutas ya resueltas.
    Todo lo anterior -- normalizar separadores, rechazar `..` y absolutos --
    es solo para fallar rápido y con un motivo claro en el log; en Windows,
    `PurePosixPath` mete una ruta con `\\` en una sola parte (ni `".."` ni
    `is_absolute()` la detectan: auditoría de seguridad M17, H2), así que un
    día que alguien retire la comprobación final creyendo que el filtro
    temprano ya basta, volvería a abrir el mismo *path traversal* que esta
    comprobación cierra.
    """
    # `\\` se normaliza a `/` **antes** de construir `PurePosixPath`, porque
    # `PurePosixPath` no reconoce `\\` como separador: sin esto, una fila
    # corrupta con `..\\..\\etc\\passwd` llega al filtro de abajo como una
    # única parte opaca, en vez de como los componentes `".."` que el filtro
    # sabe reconocer.
    reference = PurePosixPath(storage_ref.replace("\\", "/"))
    # `PurePosixPath("").parts` es `()`: sin esta comprobación, un
    # `storage_ref` vacío (fila corrupta) no tropezaría con ningún filtro de
    # abajo y el candidato acabaría siendo la propia raíz de medios, que sí
    # está "dentro" de sí misma (auditoría de seguridad M17, H3).
    if not reference.parts or reference.is_absolute() or ".." in reference.parts:
        logger.error("media.audio: storage_ref fuera de la raíz de medios")
        return None
    root = media_root.resolve()
    candidate = (root / Path(*reference.parts)).resolve()
    # Defensa en profundidad: con partes no vacías ya no debería poder pasar,
    # pero servir la raíz misma (p. ej. un enlace simbólico interno a ".")
    # tiene el mismo problema que servirla por una referencia vacía.
    if candidate == root or not candidate.is_relative_to(root):
        logger.error("media.audio: storage_ref resuelve fuera de la raíz de medios")
        return None
    return candidate
