"""Puerto y adaptador de ListenBrainz: artistas parecidos (Labs) y grabaciones top de un artista.

Solo habla con ListenBrainz y no escribe nada. No reintenta: devuelve `RATE_LIMITED` con el
`Retry-After` (y aplaza al limitador del servicio) y deja la espera a quien lo llama. Nunca lanza por
un fallo de red: lo traduce a un estado.

El token del usuario solo viaja en la cabecera `Authorization` de la peticion en curso: el adaptador
no lo guarda, los resultados no lo llevan y ningun log lo escribe.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Protocol

import httpx

from melora.platform.service_pacer import MAX_DEFERRAL_SECONDS, ServicePacer

logger = logging.getLogger(__name__)

SIMILAR_ARTISTS_URL = "https://labs.api.listenbrainz.org/similar-artists/json"
TOP_RECORDINGS_URL_TEMPLATE = (
    "https://api.listenbrainz.org/1/popularity/top-recordings-for-artist/{artist_mbid}"
)
#: El algoritmo con el que se midio el reparto de `score` (100 vecinos por artista).
SIMILAR_ARTISTS_ALGORITHM = (
    "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
)
#: Labs tarda 9-15 s por peticion y un intento con 30 s llego a caducar.
LABS_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
LABS_TOTAL_DEADLINE_SECONDS = 90.0
API_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
API_TOTAL_DEADLINE_SECONDS = 40.0
#: Los vecinos de Labs son unos 100 objetos (decenas de KB).
SIMILAR_ARTISTS_MAX_BODY_BYTES = 1024 * 1024
#: El endpoint de top ignora `count`/`limit` y devuelve todas las grabaciones (~1 MB para Led Zeppelin).
TOP_RECORDINGS_MAX_BODY_BYTES = 8 * 1024 * 1024
_REPOSITORY_URL = "https://github.com/twindragon97/Melora"


class ListenBrainzStatus(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    TOKEN_REJECTED = "token_rejected"
    NO_TOKEN = "no_token"
    TOO_LARGE = "too_large"
    MALFORMED = "malformed"


@dataclass(frozen=True, slots=True)
class SimilarArtist:
    mbid: str
    name: str
    #: `score / max(score)` dentro de la propia respuesta: en (0, 1], y 1.0 para el primero.
    score: float


@dataclass(frozen=True, slots=True)
class TopRecording:
    recording_mbid: str
    title: str
    length_ms: int | None
    #: Posicion por popularidad, desde 1.
    rank: int


@dataclass(frozen=True, slots=True)
class SimilarArtistsResult:
    status: ListenBrainzStatus
    artists: tuple[SimilarArtist, ...] = ()
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class TopRecordingsResult:
    status: ListenBrainzStatus
    recordings: tuple[TopRecording, ...] = ()
    retry_after_seconds: float | None = None


class ListenBrainzProvider(Protocol):
    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        """Artistas parecidos a `artist_mbid`, con el peso normalizado al mayor de la respuesta."""
        ...

    async def top_recordings(
        self, artist_mbid: str, *, token: str | None, limit: int
    ) -> TopRecordingsResult:
        """Las `limit` grabaciones mas populares del artista; sin token no hace ninguna peticion."""
        ...


@dataclass(frozen=True, slots=True)
class _Response:
    status_code: int
    retry_after: str | None
    body: bytes | None  # `None` si paso del tope


class ListenBrainzAdapter:
    def __init__(self, *, client: httpx.AsyncClient, pacer: ServicePacer, version: str) -> None:
        self._client = client
        self._pacer = pacer
        self._user_agent = f"Melora/{version} ( {_REPOSITORY_URL} )"

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        outcome = await self._get(
            SIMILAR_ARTISTS_URL,
            params={"artist_mbids": artist_mbid, "algorithm": SIMILAR_ARTISTS_ALGORITHM},
            headers={},
            timeout=LABS_TIMEOUT,
            deadline_seconds=LABS_TOTAL_DEADLINE_SECONDS,
            max_body_bytes=SIMILAR_ARTISTS_MAX_BODY_BYTES,
        )
        if isinstance(outcome, ListenBrainzStatus):
            return SimilarArtistsResult(outcome)
        status, retry_after, body = _classify(outcome, token_used=False)
        if body is None:
            return SimilarArtistsResult(status, retry_after_seconds=retry_after)
        artists = _parse_similar_artists(body)
        if artists is None:
            logger.warning("listenbrainz: respuesta de similares con forma inesperada")
            return SimilarArtistsResult(ListenBrainzStatus.MALFORMED)
        if not artists:
            return SimilarArtistsResult(ListenBrainzStatus.NOT_FOUND)
        return SimilarArtistsResult(ListenBrainzStatus.OK, artists=artists)

    async def top_recordings(
        self, artist_mbid: str, *, token: str | None, limit: int
    ) -> TopRecordingsResult:
        if limit < 1:
            raise ValueError("limit debe ser al menos 1")
        if token is None or not token.strip():
            return TopRecordingsResult(ListenBrainzStatus.NO_TOKEN)
        outcome = await self._get(
            TOP_RECORDINGS_URL_TEMPLATE.format(artist_mbid=artist_mbid),
            params={},
            headers={"Authorization": f"Token {token}"},
            timeout=API_TIMEOUT,
            deadline_seconds=API_TOTAL_DEADLINE_SECONDS,
            max_body_bytes=TOP_RECORDINGS_MAX_BODY_BYTES,
        )
        if isinstance(outcome, ListenBrainzStatus):
            return TopRecordingsResult(outcome)
        status, retry_after, body = _classify(outcome, token_used=True)
        if body is None:
            return TopRecordingsResult(status, retry_after_seconds=retry_after)
        recordings = _parse_top_recordings(body, limit)
        if recordings is None:
            logger.warning("listenbrainz: respuesta de top con forma inesperada")
            return TopRecordingsResult(ListenBrainzStatus.MALFORMED)
        if not recordings:
            return TopRecordingsResult(ListenBrainzStatus.NOT_FOUND)
        return TopRecordingsResult(ListenBrainzStatus.OK, recordings=recordings)

    async def _get(
        self,
        url: str,
        *,
        params: dict[str, str],
        headers: dict[str, str],
        timeout: httpx.Timeout,
        deadline_seconds: float,
        max_body_bytes: int,
    ) -> _Response | ListenBrainzStatus:
        """La respuesta, o el estado que traduce un fallo de red, de plazo o de tamano."""
        await self._pacer.wait_turn()
        try:
            async with asyncio.timeout(deadline_seconds):
                response = await self._read(url, params, headers, timeout, max_body_bytes)
        except TimeoutError:
            logger.warning("listenbrainz: plazo total agotado")
            return ListenBrainzStatus.UNAVAILABLE
        except httpx.HTTPError as error:
            # Solo el tipo: el texto de un error de red podria arrastrar la URL o cabeceras.
            logger.warning("listenbrainz: sin respuesta (%s)", type(error).__name__)
            return ListenBrainzStatus.UNAVAILABLE
        except Exception as error:
            logger.warning("listenbrainz: fallo inesperado al pedir (%s)", type(error).__name__)
            return ListenBrainzStatus.UNAVAILABLE
        if response.body is None:
            logger.warning("listenbrainz: cuerpo por encima del tope de %d bytes", max_body_bytes)
            return ListenBrainzStatus.TOO_LARGE
        if response.status_code == 429:
            # Quien llama recibe el estado; ademas, la proxima peticion de este servicio espera.
            self._pacer.defer(_parse_retry_after(response.retry_after) or 0.0)
        return response

    async def _read(
        self,
        url: str,
        params: dict[str, str],
        headers: dict[str, str],
        timeout: httpx.Timeout,
        max_body_bytes: int,
    ) -> _Response:
        request_headers = {"User-Agent": self._user_agent, "Accept": "application/json", **headers}
        async with self._client.stream(
            "GET", url, params=params, headers=request_headers, timeout=timeout
        ) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > max_body_bytes:
                    return _Response(response.status_code, None, None)
            return _Response(response.status_code, response.headers.get("Retry-After"), bytes(body))


def _classify(
    response: _Response, *, token_used: bool
) -> tuple[ListenBrainzStatus, float | None, bytes | None]:
    """Estado, `Retry-After` y el cuerpo a interpretar (solo con un 200)."""
    code = response.status_code
    if code == 200:
        return ListenBrainzStatus.OK, None, response.body
    if code == 429:
        logger.warning("listenbrainz: limitado")
        return ListenBrainzStatus.RATE_LIMITED, _parse_retry_after(response.retry_after), None
    if code == 404:
        return ListenBrainzStatus.NOT_FOUND, None, None
    if code in (401, 403) and token_used:
        logger.warning("listenbrainz: token rechazado, status=%d", code)
        return ListenBrainzStatus.TOKEN_REJECTED, None, None
    logger.warning("listenbrainz: status inesperado=%d", code)
    if code >= 500:
        return ListenBrainzStatus.UNAVAILABLE, None, None
    return ListenBrainzStatus.MALFORMED, None, None


def _load(body: bytes) -> object | None:
    try:
        return json.loads(body)
    except Exception:
        # `ValueError` por JSON roto, pero tambien `RecursionError` por anidamiento profundo.
        return None


def _parse_similar_artists(body: bytes) -> tuple[SimilarArtist, ...] | None:
    """Vecinos con el peso normalizado, o `None` si la forma no es la esperada.

    Un vecino sin MBID, nombre o `score` numerico positivo invalida la respuesta entera: normalizar
    con un maximo que no se pudo leer bien daria pesos falsos.
    """
    items = _load(body)
    if not isinstance(items, list):
        return None
    parsed: list[tuple[str, str, float]] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        mbid, name, score = item.get("artist_mbid"), item.get("name"), item.get("score")
        if not isinstance(mbid, str) or not mbid or not isinstance(name, str) or not name:
            return None
        if isinstance(score, bool) or not isinstance(score, int | float):
            return None
        if not math.isfinite(score) or score <= 0:
            return None
        parsed.append((mbid, name, float(score)))
    if not parsed:
        return ()
    highest = max(score for _, _, score in parsed)
    return tuple(SimilarArtist(mbid, name, score / highest) for mbid, name, score in parsed)


def _parse_top_recordings(body: bytes, limit: int) -> tuple[TopRecording, ...] | None:
    """Las `limit` primeras grabaciones validas, en el orden de la respuesta (ya por popularidad).

    Una entrada sin MBID o titulo se salta (un top de ~1500 no se pierde por una fila rara); si la
    lista trae filas pero ninguna es valida, la forma es inesperada.
    """
    items = _load(body)
    if not isinstance(items, list):
        return None
    recordings: list[TopRecording] = []
    for item in items:
        if len(recordings) >= limit:
            break
        if not isinstance(item, dict):
            continue
        mbid, title, length = item.get("recording_mbid"), item.get("recording_name"), item.get("length")
        if not isinstance(mbid, str) or not mbid or not isinstance(title, str) or not title:
            continue
        length_ms = length if isinstance(length, int) and not isinstance(length, bool) and length > 0 else None
        recordings.append(TopRecording(mbid, title, length_ms, rank=len(recordings) + 1))
    if items and not recordings:
        return None
    return tuple(recordings)


def _parse_retry_after(value: str | None) -> float | None:
    """Segundos o fecha HTTP, con el mismo tope que el limitador; `None` si falta o no se entiende."""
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
    return min(max(seconds, 0.0), MAX_DEFERRAL_SECONDS)
