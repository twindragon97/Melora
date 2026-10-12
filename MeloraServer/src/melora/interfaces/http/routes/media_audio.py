"""`GET`/`HEAD /api/v1/media/audio/{asset_id}` (M17 P3, ADR-0008 §5.2, ADR-0006 §9).

Sirve los bytes de un asset ya materializado, con `Range`. Solo T0 y T1 (D-120):
el fichero tal cual. No hay transcodificación, ni caché de ella, ni ffmpeg; los
perfiles que la exigirían no están en `PLAYBACK_PROFILES` y vuelven con D-72.

La autorización (`media_authorization.authorize_audio_request`) es una
dependencia de la ruta y por tanto **se resuelve antes de este handler**: el
ticket y la sesión se validan antes de mirar `Range` (ADR-0006 §9.6).

Qué no aparece nunca en la respuesta: atribución, solicitante, popularidad ni
actividad de otros usuarios (frontera 3 de ADR-0003, D-45, D-47), ni si la
instancia usa credenciales Premium (D-71). El lector de `audio_asset` ni
siquiera selecciona esas columnas. Y el ticket no se escribe en ningún log.

Un asset `available` cuyo fichero falta, cambió de tamaño o tiene un contenedor
desconocido responde `404` y se registra: servir un `Content-Length` o un
`ETag` que la realidad contradice es peor que no servir.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from melora.interfaces.http.capability import requires_media_ticket_or_session
from melora.interfaces.http.problem_json import problem_response
from melora.media.byte_range import Delivery, decide_delivery
from melora.media.profiles import DEFAULT_PLAYBACK_PROFILE, PLAYBACK_PROFILES, PROFILE_VERSION
from melora.media.servable_audio import (
    ServableAudio,
    ServableAudioReader,
    resolve_storage_path,
)
from melora.media.ticket import AUDIO_TICKET_TTL
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_CHUNK_BYTES = 256 * 1024
_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

#: El contenido de un asset y perfil no cambia (el `ETag` sale de su hash), y
#: no se anuncia más vida que la del ticket que lo autorizó: una caché del
#: cliente nunca conserva el audio más allá de la autorización que lo sirvió.
#: `private`, nunca `public` (D-25): una caché compartida revelaría catálogo.
_CACHE_CONTROL = f"private, max-age={int(AUDIO_TICKET_TTL.total_seconds())}, immutable"


def _etag(audio: ServableAudio, profile: str) -> str:
    """Fuerte (RFC 9110 §8.8.1): el hash del fichero publicado, el perfil y su versión."""
    return f'"{audio.content_sha256}-{profile}-v{PROFILE_VERSION}"'


def _entity_headers(
    audio: ServableAudio, profile: str, etag: str, content_type: str
) -> dict[str, str]:
    return {
        "Accept-Ranges": "bytes",
        "Cache-Control": _CACHE_CONTROL,
        "Content-Type": content_type,
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "X-Melora-Codec": audio.codec,
        "X-Melora-Bitrate": str(audio.bitrate_bps),
        "X-Melora-Sample-Rate": str(audio.sample_rate_hz),
        "X-Melora-Channels": str(audio.channels),
        "X-Melora-Duration-Ms": str(audio.duration_ms),
        "X-Melora-Profile": profile,
    }


async def _stream_range(path: Path, first_byte: int, length: int) -> AsyncIterator[bytes]:
    """Lee `length` bytes desde `first_byte` en trozos, sin bloquear el bucle de eventos.

    El fichero se abre aquí dentro y no antes para que `with` lo cierre en
    cualquier caso, incluida una desconexión del cliente a mitad de envío.
    """
    with path.open("rb") as handle:
        handle.seek(first_byte)
        remaining = length
        while remaining > 0:
            chunk = await asyncio.to_thread(handle.read, min(_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
        if remaining > 0:
            # Inalcanzable hoy: el almacén es inmutable y direccionado por
            # contenido, y el tamaño ya se cotejó contra `stat` antes de
            # llegar aquí. Si algún día deja de serlo, que quede en el log en
            # vez de como un audio cortado sin ningún rastro.
            logger.error(
                "media.audio: lectura corta de %s, faltaron %d de %d bytes",
                path,
                remaining,
                length,
            )


def _not_found(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="not_found",
        detail="El audio solicitado no está disponible.",
        request_id=request_id,
    )


def _database_unavailable(request_id: str | None) -> JSONResponse:
    logger.error("media.audio: base de datos no disponible (request_id=%s)", request_id)
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers["Retry-After"] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


def build_media_audio_router(reader: ServableAudioReader, media_root: Path) -> APIRouter:
    router = APIRouter()

    @router.api_route(
        "/api/v1/media/audio/{asset_id}",
        methods=["GET", "HEAD"],
        include_in_schema=False,
        **requires_media_ticket_or_session(),
    )
    async def serve_audio(
        request: Request,
        asset_id: str,
        prf: str = Query(default=DEFAULT_PLAYBACK_PROFILE),
    ) -> Response:
        request_id = getattr(request.state, "request_id", None)

        # `asset_id` es `str` y no `UUID`: la guarda de autorización ya corrió, y
        # un identificador mal formado debe ser `404` para quien está autorizado,
        # no un `422` que se resolvería antes de comprobar quién pregunta.
        try:
            parsed_asset_id = UUID(asset_id)
        except ValueError:
            return _not_found(request_id)
        # Con ticket, un perfil ajeno ya falló por `PROFILE_MISMATCH`; con Bearer
        # llega aquí, y servirlo bajo un nombre inventado mentiría en
        # `X-Melora-Profile`.
        if prf not in PLAYBACK_PROFILES:
            return _not_found(request_id)
        try:
            audio = await reader.find_available(parsed_asset_id)
        except DatabaseUnavailableError:
            return _database_unavailable(request_id)
        if audio is None:
            return _not_found(request_id)

        content_type = audio.content_type
        path = resolve_storage_path(media_root, audio.storage_ref)
        if content_type is None or path is None:
            logger.error(
                "media.audio: asset no servible, contenedor o ruta inválidos "
                "(asset=%s, request_id=%s)",
                parsed_asset_id,
                request_id,
            )
            return _not_found(request_id)

        try:
            size = (await asyncio.to_thread(path.stat)).st_size
        except OSError:
            logger.error(
                "media.audio: el fichero de un asset disponible no existe "
                "(asset=%s, request_id=%s)",
                parsed_asset_id,
                request_id,
            )
            return _not_found(request_id)
        if size != audio.byte_size:
            logger.error(
                "media.audio: el tamaño del fichero no coincide con la fila "
                "(asset=%s, esperado=%d, real=%d, request_id=%s)",
                parsed_asset_id,
                audio.byte_size,
                size,
                request_id,
            )
            return _not_found(request_id)

        etag = _etag(audio, prf)
        decision = decide_delivery(
            size=size,
            etag=etag,
            range_header=request.headers.get("range"),
            if_range_header=request.headers.get("if-range"),
            if_none_match_header=request.headers.get("if-none-match"),
        )

        if decision.delivery is Delivery.NOT_MODIFIED:
            # RFC 9110 §15.4.5: solo las cabeceras de validación y de caché.
            return Response(
                status_code=304,
                headers={"ETag": etag, "Cache-Control": _CACHE_CONTROL},
            )
        if decision.delivery is Delivery.UNSATISFIABLE:
            return Response(
                status_code=416,
                headers={
                    "Content-Range": f"bytes */{size}",
                    "Accept-Ranges": "bytes",
                    "Cache-Control": _CACHE_CONTROL,
                },
            )

        headers = _entity_headers(audio, prf, etag, content_type)
        headers["Content-Length"] = str(decision.length)
        status_code = 200
        if decision.delivery is Delivery.PARTIAL:
            status_code = 206
            headers["Content-Range"] = f"bytes {decision.first_byte}-{decision.last_byte}/{size}"

        if request.method == "HEAD":
            return Response(status_code=status_code, headers=headers)
        return StreamingResponse(
            _stream_range(path, decision.first_byte, decision.length),
            status_code=status_code,
            headers=headers,
        )

    return router
