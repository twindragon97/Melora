"""Puerto y adaptador de MusicBrainz: del canal de YouTube Music a un MBID (ADR-0025, S26).

Solo habla con MusicBrainz y no escribe nada: quien decide cuando consultar
(ritmo, caches, reintentos) es el trabajo del worker (S27). MusicBrainz admite
~1 peticion/s por IP y contesta 503 a todo si se supera, de modo que el adaptador
no reintenta: devuelve `RATE_LIMITED` con el `Retry-After` y deja la espera a
quien lo llama.

Ningun fallo se confunde con "no existe" (ADR-0002 §5). `UNAVAILABLE` es "no hay
respuesta util sobre nadie" (red, timeout, plazo total, 5xx): no dice nada del canal.
`UNUSABLE` es "respondio, pero no se puede usar" (4xx inesperado, cuerpo roto o
demasiado grande): el worker lo cuenta contra el tope de intentos de esa fila.
`NOT_FOUND` es solo un 404 o una respuesta sin artistas.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Protocol

import httpx

from melora.platform.config import validate_musicbrainz_contact

logger = logging.getLogger(__name__)

MUSICBRAINZ_URL_ENDPOINT = "https://musicbrainz.org/ws/2/url"
_CHANNEL_URL_TEMPLATES = (
    "https://music.youtube.com/channel/{channel_id}",
    "https://www.youtube.com/channel/{channel_id}",
)
#: Explicito para que un cambio de cliente no cambie el limite sin que se note.
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
#: `httpx.Timeout` es por lectura: un goteo lento lo esquivaria, asi que ademas hay un plazo total.
TOTAL_DEADLINE_SECONDS = 15.0
#: Tope al cuerpo (la respuesta esperada son unos pocos KB); se corta antes de decodificar.
MAX_BODY_BYTES = 1024 * 1024
#: Tope a lo que MusicBrainz pueda mandar en `Retry-After`, para que un valor absurdo no pare la cola.
MAX_RETRY_AFTER_SECONDS = 3600.0
_RATE_LIMIT_STATUSES = frozenset({429, 503})


class MbidStatus(StrEnum):
    RESOLVED = "resolved"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    UNUSABLE = "unusable"
    DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class MbidResult:
    status: MbidStatus
    mbid: str | None = None
    retry_after_seconds: float | None = None


class MusicBrainzProvider(Protocol):
    async def artist_for_channel(self, channel_id: str) -> MbidResult:
        """El MBID del artista cuyo canal de YouTube Music es `channel_id`."""
        ...


class MusicBrainzAdapter:
    """`contact=None` apaga el adaptador: no se hace ninguna peticion."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        contact: str | None,
        version: str,
        total_deadline_seconds: float = TOTAL_DEADLINE_SECONDS,
    ) -> None:
        self._client = client
        self._total_deadline_seconds = total_deadline_seconds
        self._user_agent = (
            None
            if contact is None
            else f"Melora/{version} ( {validate_musicbrainz_contact(contact)} )"
        )

    async def artist_for_channel(self, channel_id: str) -> MbidResult:
        if self._user_agent is None:
            return MbidResult(MbidStatus.DISABLED)
        params = [
            ("resource", template.format(channel_id=channel_id))
            for template in _CHANNEL_URL_TEMPLATES
        ]
        params += [("inc", "artist-rels"), ("fmt", "json")]
        try:
            async with asyncio.timeout(self._total_deadline_seconds):
                status_code, retry_after, body = await self._fetch(params)
        except TimeoutError:
            logger.warning("musicbrainz: plazo total agotado")
            return MbidResult(MbidStatus.UNAVAILABLE)
        except httpx.HTTPError:
            logger.warning("musicbrainz: sin respuesta (red o timeout)")
            return MbidResult(MbidStatus.UNAVAILABLE)
        except Exception:
            # Cualquier otro fallo de peticion o lectura (p. ej. codificacion) es "no disponible".
            logger.warning("musicbrainz: fallo inesperado al pedir", exc_info=True)
            return MbidResult(MbidStatus.UNAVAILABLE)
        if body is None:
            logger.warning("musicbrainz: cuerpo por encima del tope de %d bytes", MAX_BODY_BYTES)
            return MbidResult(MbidStatus.UNUSABLE)
        return _interpret(status_code, retry_after, lambda: json.loads(body))

    async def _fetch(self, params: list[tuple[str, str]]) -> tuple[int, str | None, bytes | None]:
        """Estado, `Retry-After` y cuerpo; el cuerpo es `None` si pasa del tope."""
        assert self._user_agent is not None
        async with self._client.stream(
            "GET",
            MUSICBRAINZ_URL_ENDPOINT,
            params=params,
            headers={"User-Agent": self._user_agent, "Accept": "application/json"},
            timeout=REQUEST_TIMEOUT,
        ) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BODY_BYTES:
                    return response.status_code, None, None
            return response.status_code, response.headers.get("Retry-After"), bytes(body)


def _interpret(status_code: int, retry_after: str | None, load_json: Callable[[], object]) -> MbidResult:
    if status_code in _RATE_LIMIT_STATUSES:
        logger.warning("musicbrainz: limitado, status=%d", status_code)
        return MbidResult(
            MbidStatus.RATE_LIMITED,
            retry_after_seconds=_parse_retry_after(retry_after),
        )
    if status_code == 404:
        return MbidResult(MbidStatus.NOT_FOUND)
    if status_code != 200:
        logger.warning("musicbrainz: status inesperado=%d", status_code)
        if status_code >= 500:
            return MbidResult(MbidStatus.UNAVAILABLE)  # el servidor cae: no habla de este canal
        return MbidResult(MbidStatus.UNUSABLE)
    mbids = _artist_mbids(load_json)
    if mbids is None:
        logger.warning("musicbrainz: respuesta con forma inesperada")
        return MbidResult(MbidStatus.UNUSABLE)
    if len(mbids) == 1:
        return MbidResult(MbidStatus.RESOLVED, mbid=next(iter(mbids)))
    if not mbids:
        return MbidResult(MbidStatus.NOT_FOUND)
    logger.info("musicbrainz: ambiguo, candidatos=%d", len(mbids))
    return MbidResult(MbidStatus.AMBIGUOUS)


def _artist_mbids(load_json: Callable[[], object]) -> set[str] | None:
    """MBID distintos de las relaciones artista->URL, o `None` si la forma no es la esperada.

    Con varios `resource` MusicBrainz envuelve las URL en `urls`; con uno devuelve la URL suelta.
    """
    try:
        body = load_json()
    except Exception:
        # `ValueError` por JSON roto, pero tambien `RecursionError` por anidamiento profundo.
        return None
    if not isinstance(body, dict):
        return None
    urls = body["urls"] if "urls" in body else [body]
    if not isinstance(urls, list):
        return None
    mbids: set[str] = set()
    for url in urls:
        relations = url.get("relations", []) if isinstance(url, dict) else None
        if not isinstance(relations, list):
            return None
        for relation in relations:
            if not isinstance(relation, dict) or relation.get("target-type") != "artist":
                continue
            artist = relation.get("artist")
            artist_id = artist.get("id") if isinstance(artist, dict) else None
            if not isinstance(artist_id, str) or not artist_id:
                return None
            mbids.add(artist_id)
    return mbids


def _parse_retry_after(value: str | None) -> float | None:
    """Segundos o fecha HTTP; `None` si falta o no se entiende (quien llama usa su backoff)."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        seconds = (moment - datetime.now(UTC)).total_seconds()
    if math.isnan(seconds):
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECONDS)
