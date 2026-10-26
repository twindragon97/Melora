"""De los datos de un vídeo a lo que se va a dar de alta (M7 S17, primera mitad; ADR-0020 §1.1).

`plan_materialization` es **pura**: valida D-153, la duración y los topes de
texto y produce todo lo que la transacción de alta necesita. No toca la base de
datos. La identidad del artista se resuelve aparte (`artist_identity`).

Rechazar antes que inventar: sin título, sin autor o sin duración no hay pista
(ADR-0001: duración desconocida no es cero; `duration_ms_canonical` es NOT NULL).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace

from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.catalog.variant import VariantDescriptor, variant_key
from melora.platform.errors import MeloraError
from melora.providers.catalog import (
    ALLOWED_VIDEO_TYPES,
    MUSIC_VIDEO_TYPE,
    OFFICIAL_AUDIO_VIDEO_TYPE,
    ArtistRef,
    ImageRef,
    SongDetails,
)

#: Tope de caracteres de título y de nombre de artista (ADR-0020 §1.1). Se corta,
#: no se descarta: el cliente lo pinta como texto plano.
MAX_TEXT_LENGTH = 500

#: Techo de duración: 24 h. `duration_ms_canonical` es `Integer` (migración 0006) y un
#: `lengthSeconds` desmedido desbordaría en `* 1000` como 503 reintentable para siempre.
MAX_DURATION_SECONDS = 24 * 60 * 60

_PLAYABLE_STATUS = "OK"
# M11 aún no extrae la variante del título (ADR-0001 §4): hasta entonces toda
# pista materializada es la versión original sin etiqueta.
_DEFAULT_VERSION_TYPE = "original"
_UNKNOWN_EXPLICITNESS = "unknown"

NOT_OFFICIAL_VIDEO_ERROR_CODE = "video_not_official"
NOT_OFFICIAL_VIDEO_HTTP_STATUS = 422
VIDEO_NOT_AUDIO_ERROR_CODE = "video_not_audio"
VIDEO_NOT_AUDIO_HTTP_STATUS = 422
MISSING_DURATION_ERROR_CODE = "video_duration_missing"
MISSING_DURATION_HTTP_STATUS = 422
INCOMPLETE_VIDEO_ERROR_CODE = "video_details_incomplete"
INCOMPLETE_VIDEO_HTTP_STATUS = 422


class NotOfficialVideoError(MeloraError):
    """`videoType` fuera de la lista de permitidos o `playabilityStatus` distinto de OK."""

    code = NOT_OFFICIAL_VIDEO_ERROR_CODE
    http_status = NOT_OFFICIAL_VIDEO_HTTP_STATUS

    def __init__(self) -> None:
        super().__init__("El vídeo no es un audio o videoclip oficial reproducible.")


class VideoNotAudioError(MeloraError):
    """Videoclip oficial (OMV): no se descarga desde un resultado de búsqueda (D-162).

    Se rechaza antes de escribir nada; la grabación se obtiene por su audio (ATV).
    """

    code = VIDEO_NOT_AUDIO_ERROR_CODE
    http_status = VIDEO_NOT_AUDIO_HTTP_STATUS

    def __init__(self) -> None:
        super().__init__("El resultado es un videoclip, no la versión de audio.")


class MissingDurationError(MeloraError):
    """Sin duración válida: ausente, no positiva o por encima del techo de 24 h.

    No se inventa ni hay segunda llamada; un valor fuera de rango es un 422
    definitivo, no un 503 que el cliente reintentaría para siempre.
    """

    code = MISSING_DURATION_ERROR_CODE
    http_status = MISSING_DURATION_HTTP_STATUS

    def __init__(self) -> None:
        super().__init__("El vídeo no tiene una duración válida.")


class IncompleteVideoDetailsError(MeloraError):
    """Falta título o autor: sin ellos no hay pista ni artista que crear."""

    code = INCOMPLETE_VIDEO_ERROR_CODE
    http_status = INCOMPLETE_VIDEO_HTTP_STATUS

    def __init__(self) -> None:
        super().__init__("El proveedor no informa del título o del autor del vídeo.")


@dataclass(frozen=True, slots=True)
class MaterializationPlan:
    """Todo lo que la transacción de alta necesita, ya validado."""

    video_id: str
    title: str
    title_normalized: str
    descriptor: VariantDescriptor
    variant_key: str
    duration_ms: int
    artist_name: str
    artist_name_normalized: str
    normalizer_version: int
    #: Canal de YouTube Music del artista, solo si es de fiar (ver `plan_materialization`).
    youtube_music_artist_id: str | None = None
    #: Imágenes del vídeo tal y como las dio el proveedor; la carátula de la pista (S-bf1).
    images: tuple[ImageRef, ...] = ()
    #: Lo rellena `prepare_materialization_plan` tras registrar la fuente; el plan puro lo deja vacío.
    track_artwork_id: uuid.UUID | None = None


def plan_materialization(details: SongDetails) -> MaterializationPlan:
    if (
        details.video_type not in ALLOWED_VIDEO_TYPES
        or details.playability_status != _PLAYABLE_STATUS
    ):
        raise NotOfficialVideoError
    if details.video_type == MUSIC_VIDEO_TYPE:
        raise VideoNotAudioError
    if details.duration_s is None or not 0 < details.duration_s <= MAX_DURATION_SECONDS:
        raise MissingDurationError
    title = _capped(details.title)
    artist_name = _capped(details.author)
    if title is None or artist_name is None:
        raise IncompleteVideoDetailsError

    descriptor = VariantDescriptor(
        version_type=_DEFAULT_VERSION_TYPE,
        explicitness=_UNKNOWN_EXPLICITNESS,
        version_label="",
        remaster_year=None,
        is_official_audio=details.video_type == OFFICIAL_AUDIO_VIDEO_TYPE,
    )
    return MaterializationPlan(
        video_id=details.video_id,
        title=title,
        title_normalized=normalize_title(title),
        descriptor=descriptor,
        variant_key=variant_key(descriptor),
        duration_ms=details.duration_s * 1000,
        artist_name=artist_name,
        artist_name_normalized=normalize_name(artist_name),
        normalizer_version=NORMALIZER_VERSION,
        # Solo en ATV el `channelId` del vídeo es el artista (medido 8/8; en OMV 0/3,
        # ADR-0025 §2): en cualquier otro tipo es otro canal y no se usa.
        youtube_music_artist_id=(
            details.channel_id if details.video_type == OFFICIAL_AUDIO_VIDEO_TYPE else None
        ),
        images=details.images,
    )


def apply_artist_credit(plan: MaterializationPlan, credit: ArtistRef | None) -> MaterializationPlan:
    """Nombra al artista nuevo con el crédito de su canal, o lo deja sin canal.

    `author` junta a los colaboradores (« Lady Gaga & Bradley Cooper ») pero
    `channelId` es solo el del primero: un artista con ese nombre se quedaría
    con el canal de otro para siempre. Sólo si el crédito trae el mismo canal
    se usa su nombre; en cualquier otro caso el canal no se asocia.
    """
    channel_id = plan.youtube_music_artist_id
    if channel_id is None:
        return plan
    credit_name = _capped(credit.name) if credit is not None else None
    if credit is None or credit.provider_id != channel_id or credit_name is None:
        return replace(plan, youtube_music_artist_id=None)
    return replace(
        plan, artist_name=credit_name, artist_name_normalized=normalize_name(credit_name)
    )


def _capped(value: str | None) -> str | None:
    """Texto sin espacios de los bordes y cortado al tope; `None` si queda vacío."""
    if value is None:
        return None
    stripped = value.strip()[:MAX_TEXT_LENGTH].strip()
    return stripped or None
