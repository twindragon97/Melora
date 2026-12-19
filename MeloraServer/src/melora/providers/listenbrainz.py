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
import unicodedata
import uuid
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
#: Tope de caracteres de un nombre, título o etiqueta que viene del servicio.
MAX_EXTERNAL_TEXT_LENGTH = 512
#: Mayor valor de una columna `integer`: un entero externo no se escribe por encima.
MAX_INTEGER_COLUMN = 2_147_483_647
#: Una grabación más larga que un día no es una duración creíble: se descarta en vez de acotarla.
MAX_RECORDING_LENGTH_MS = 24 * 60 * 60 * 1000

ARTIST_TAGS_URL_TEMPLATE = "https://musicbrainz.org/ws/2/artist/{artist_mbid}"
RECORDING_LENGTH_URL_TEMPLATE = "https://musicbrainz.org/ws/2/recording/{recording_mbid}"
TAG_RECORDINGS_URL = "https://api.listenbrainz.org/1/lb-radio/tags"
RECORDING_METADATA_URL = "https://api.listenbrainz.org/1/metadata/recording/"
#: Medido: con 200 MBID el servicio devolvio 198; 100 es un lote seguro.
RECORDING_METADATA_BATCH_SIZE = 100
#: 100 grabaciones son ~100 KB; el resto de respuestas de esta mitad son de unos pocos KB.
SMALL_RESPONSE_MAX_BODY_BYTES = 2 * 1024 * 1024
#: ListenBrainz limita con 429; MusicBrainz limita con 429 y tambien con 503 (con `Retry-After`).
_LISTENBRAINZ_RATE_LIMITED = frozenset({429})
_MUSICBRAINZ_RATE_LIMITED = frozenset({429, 503})
#: Control (Cc, con NUL) y sustitutos (Cs, que no se codifican en UTF-8).
_DROPPED_CATEGORIES = frozenset({"Cc", "Cs"})
#: Controles bidi de incrustacion, anulacion y aislamiento (U+202A-U+202E, U+2066-U+2069): pueden invertir el
#: texto que ven todos los usuarios. Ellos y los Cc que no son espacio (el NUL lo rechaza PostgreSQL) son lo que
#: separa la clave de la del catalogo, que conserva el resto de caracteres de formato (ZWNJ, ZWJ, LRM/RLM, guion
#: blando, etiquetas de bandera...); el NFC previo aun separa algun signo aislado (U+1FFD), que no se da en nombres.
_BIDI_OVERRIDE_CONTROLS = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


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


@dataclass(frozen=True, slots=True)
class ArtistTag:
    name: str
    #: Votos de MusicBrainz; sera el peso de la etiqueta.
    count: int


@dataclass(frozen=True, slots=True)
class TagRecording:
    recording_mbid: str
    #: Votos de la etiqueta sobre esa grabacion, si la respuesta los trae.
    tag_count: int | None


@dataclass(frozen=True, slots=True)
class RecordingMetadata:
    recording_mbid: str
    title: str
    artist_name: str | None
    length_ms: int | None


@dataclass(frozen=True, slots=True)
class ArtistTagsResult:
    status: ListenBrainzStatus
    tags: tuple[ArtistTag, ...] = ()
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class TagRecordingsResult:
    status: ListenBrainzStatus
    recordings: tuple[TagRecording, ...] = ()
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class RecordingMetadataResult:
    """Con un lote fallido, `recordings` lleva lo de los lotes anteriores y `status` el del fallido."""

    status: ListenBrainzStatus
    recordings: tuple[RecordingMetadata, ...] = ()
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class RecordingLengthResult:
    status: ListenBrainzStatus
    length_ms: int | None = None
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

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        """Generos y etiquetas de MusicBrainz del artista, con sus votos."""
        ...

    async def tag_recordings(self, tag: str, *, count: int) -> TagRecordingsResult:
        """Hasta `count` MBID de grabacion etiquetados con `tag`."""
        ...

    async def recording_metadata(self, recording_mbids: list[str]) -> RecordingMetadataResult:
        """Titulo, artista y duracion por MBID; lo que no tenga titulo se descarta."""
        ...

    async def recording_length(self, recording_mbid: str) -> RecordingLengthResult:
        """Duracion en ms de una grabacion segun MusicBrainz, o `None`."""
        ...


@dataclass(frozen=True, slots=True)
class _Response:
    status_code: int
    retry_after: str | None
    body: bytes | None  # `None` si paso del tope


class ListenBrainzAdapter:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        pacer: ServicePacer,
        version: str,
        musicbrainz_pacer: ServicePacer | None = None,
    ) -> None:
        """`pacer` espacia las peticiones a ListenBrainz; `musicbrainz_pacer`, las de MusicBrainz.

        Quien comparta la IP con otros consumidores de MusicBrainz debe pasar el mismo limitador
        que ellos; por omision el adaptador usa uno propio.
        """
        self._client = client
        self._pacer = pacer
        self._musicbrainz_pacer = musicbrainz_pacer or ServicePacer()
        self._user_agent = f"Melora/{version} ( {_REPOSITORY_URL} )"

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        mbid = _require_mbid(artist_mbid)
        outcome = await self._get(
            SIMILAR_ARTISTS_URL,
            params={"artist_mbids": mbid, "algorithm": SIMILAR_ARTISTS_ALGORITHM},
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
        mbid = _require_mbid(artist_mbid)
        if token is None or not token.strip():
            return TopRecordingsResult(ListenBrainzStatus.NO_TOKEN)
        outcome = await self._get(
            TOP_RECORDINGS_URL_TEMPLATE.format(artist_mbid=mbid),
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

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        """Generos y etiquetas de MusicBrainz del artista, con sus votos. Usa el limitador de MusicBrainz."""
        mbid = _require_mbid(artist_mbid)
        outcome = await self._get(
            ARTIST_TAGS_URL_TEMPLATE.format(artist_mbid=mbid),
            params={"inc": "tags+genres", "fmt": "json"},
            headers={},
            timeout=API_TIMEOUT,
            deadline_seconds=API_TOTAL_DEADLINE_SECONDS,
            max_body_bytes=SMALL_RESPONSE_MAX_BODY_BYTES,
            pacer=self._musicbrainz_pacer,
            rate_limited_codes=_MUSICBRAINZ_RATE_LIMITED,
            service="musicbrainz",
        )
        if isinstance(outcome, ListenBrainzStatus):
            return ArtistTagsResult(outcome)
        status, retry_after, body = _classify(
            outcome, token_used=False, rate_limited_codes=_MUSICBRAINZ_RATE_LIMITED, service="musicbrainz"
        )
        if body is None:
            return ArtistTagsResult(status, retry_after_seconds=retry_after)
        tags = _parse_artist_tags(body)
        if tags is None:
            logger.warning("musicbrainz: respuesta de etiquetas con forma inesperada")
            return ArtistTagsResult(ListenBrainzStatus.MALFORMED)
        if not tags:
            return ArtistTagsResult(ListenBrainzStatus.NOT_FOUND)
        return ArtistTagsResult(ListenBrainzStatus.OK, tags=tags)

    async def tag_recordings(self, tag: str, *, count: int) -> TagRecordingsResult:
        """Hasta `count` grabaciones etiquetadas con `tag` (solo MBID; el titulo va en `recording_metadata`)."""
        if not tag.strip():
            raise ValueError("tag no puede estar vacia")
        if count < 1:
            raise ValueError("count debe ser al menos 1")
        outcome = await self._get(
            TAG_RECORDINGS_URL,
            params={
                "tag": tag.strip(),
                "operator": "or",
                "pop_begin": "0",
                "pop_end": "100",
                "count": str(count),
            },
            headers={},
            timeout=API_TIMEOUT,
            deadline_seconds=API_TOTAL_DEADLINE_SECONDS,
            max_body_bytes=SMALL_RESPONSE_MAX_BODY_BYTES,
        )
        if isinstance(outcome, ListenBrainzStatus):
            return TagRecordingsResult(outcome)
        status, retry_after, body = _classify(outcome, token_used=False)
        if body is None:
            return TagRecordingsResult(status, retry_after_seconds=retry_after)
        recordings = _parse_tag_recordings(body, count)
        if recordings is None:
            logger.warning("listenbrainz: respuesta de grabaciones por etiqueta con forma inesperada")
            return TagRecordingsResult(ListenBrainzStatus.MALFORMED)
        if not recordings:
            return TagRecordingsResult(ListenBrainzStatus.NOT_FOUND)
        return TagRecordingsResult(ListenBrainzStatus.OK, recordings=recordings)

    async def recording_metadata(self, recording_mbids: list[str]) -> RecordingMetadataResult:
        """Titulo, artista y duracion por MBID, en lotes de 100. Se descarta lo que no tenga titulo.

        Los MBID mal formados o repetidos se ignoran (vienen de datos externos). Con un lote fallido
        se corta y se devuelve lo reunido hasta entonces junto al estado del fallo.
        """
        pending = list(dict.fromkeys(mbid for raw in recording_mbids if (mbid := _normalized_mbid(raw))))
        if not pending:
            return RecordingMetadataResult(ListenBrainzStatus.NOT_FOUND)
        collected: list[RecordingMetadata] = []
        for start in range(0, len(pending), RECORDING_METADATA_BATCH_SIZE):
            batch = pending[start : start + RECORDING_METADATA_BATCH_SIZE]
            outcome = await self._get(
                RECORDING_METADATA_URL,
                params={},
                headers={},
                timeout=API_TIMEOUT,
                deadline_seconds=API_TOTAL_DEADLINE_SECONDS,
                max_body_bytes=SMALL_RESPONSE_MAX_BODY_BYTES,
                json_body={"recording_mbids": batch, "inc": "artist"},
            )
            if isinstance(outcome, ListenBrainzStatus):
                return RecordingMetadataResult(outcome, tuple(collected))
            status, retry_after, body = _classify(outcome, token_used=False)
            if body is None:
                return RecordingMetadataResult(status, tuple(collected), retry_after)
            parsed = _parse_recording_metadata(body, set(batch))
            if parsed is None:
                logger.warning("listenbrainz: respuesta de metadatos con forma inesperada")
                return RecordingMetadataResult(ListenBrainzStatus.MALFORMED, tuple(collected))
            collected.extend(parsed)
        if not collected:
            return RecordingMetadataResult(ListenBrainzStatus.NOT_FOUND)
        return RecordingMetadataResult(ListenBrainzStatus.OK, tuple(collected))

    async def recording_length(self, recording_mbid: str) -> RecordingLengthResult:
        """Duracion en ms segun MusicBrainz (`None` si la grabacion no la tiene). Usa su limitador."""
        mbid = _require_mbid(recording_mbid)
        outcome = await self._get(
            RECORDING_LENGTH_URL_TEMPLATE.format(recording_mbid=mbid),
            params={"fmt": "json"},
            headers={},
            timeout=API_TIMEOUT,
            deadline_seconds=API_TOTAL_DEADLINE_SECONDS,
            max_body_bytes=SMALL_RESPONSE_MAX_BODY_BYTES,
            pacer=self._musicbrainz_pacer,
            rate_limited_codes=_MUSICBRAINZ_RATE_LIMITED,
            service="musicbrainz",
        )
        if isinstance(outcome, ListenBrainzStatus):
            return RecordingLengthResult(outcome)
        status, retry_after, body = _classify(
            outcome, token_used=False, rate_limited_codes=_MUSICBRAINZ_RATE_LIMITED, service="musicbrainz"
        )
        if body is None:
            return RecordingLengthResult(status, retry_after_seconds=retry_after)
        loaded = _load(body)
        if not isinstance(loaded, dict):
            logger.warning("musicbrainz: respuesta de grabacion con forma inesperada")
            return RecordingLengthResult(ListenBrainzStatus.MALFORMED)
        return RecordingLengthResult(ListenBrainzStatus.OK, length_ms=_length_ms(loaded.get("length")))

    async def _get(
        self,
        url: str,
        *,
        params: dict[str, str],
        headers: dict[str, str],
        timeout: httpx.Timeout,
        deadline_seconds: float,
        max_body_bytes: int,
        pacer: ServicePacer | None = None,
        rate_limited_codes: frozenset[int] = _LISTENBRAINZ_RATE_LIMITED,
        json_body: object | None = None,
        service: str = "listenbrainz",
    ) -> _Response | ListenBrainzStatus:
        """La respuesta, o el estado que traduce un fallo de red, de plazo o de tamano.

        Con `json_body` la peticion es un POST. `pacer` es el del servicio al que se pregunta y
        `service` el nombre que llevan sus logs.
        """
        pacer = pacer or self._pacer
        await pacer.wait_turn()
        try:
            async with asyncio.timeout(deadline_seconds):
                response = await self._read(url, params, headers, timeout, max_body_bytes, json_body)
        except TimeoutError:
            logger.warning("%s: plazo total agotado", service)
            return ListenBrainzStatus.UNAVAILABLE
        except httpx.HTTPError as error:
            # Solo el tipo: el texto de un error de red podria arrastrar la URL o cabeceras.
            logger.warning("%s: sin respuesta (%s)", service, type(error).__name__)
            return ListenBrainzStatus.UNAVAILABLE
        except Exception as error:
            logger.warning("%s: fallo inesperado al pedir (%s)", service, type(error).__name__)
            return ListenBrainzStatus.UNAVAILABLE
        if response.body is None:
            logger.warning("%s: cuerpo por encima del tope de %d bytes", service, max_body_bytes)
            return ListenBrainzStatus.TOO_LARGE
        if response.status_code in rate_limited_codes:
            # Quien llama recibe el estado; ademas, la proxima peticion de este servicio espera.
            pacer.defer(_parse_retry_after(response.retry_after) or 0.0)
        return response

    async def _read(
        self,
        url: str,
        params: dict[str, str],
        headers: dict[str, str],
        timeout: httpx.Timeout,
        max_body_bytes: int,
        json_body: object | None,
    ) -> _Response:
        request_headers = {"User-Agent": self._user_agent, "Accept": "application/json", **headers}
        method = "GET" if json_body is None else "POST"
        async with self._client.stream(
            method,
            url,
            params=params,
            headers=request_headers,
            timeout=timeout,
            json=json_body,
            # Una redirección llevaría la cabecera con el token a otro destino: se trata como respuesta inesperada.
            follow_redirects=False,
        ) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > max_body_bytes:
                    return _Response(response.status_code, None, None)
            return _Response(response.status_code, response.headers.get("Retry-After"), bytes(body))


def _classify(
    response: _Response,
    *,
    token_used: bool,
    rate_limited_codes: frozenset[int] = _LISTENBRAINZ_RATE_LIMITED,
    service: str = "listenbrainz",
) -> tuple[ListenBrainzStatus, float | None, bytes | None]:
    """Estado, `Retry-After` y el cuerpo a interpretar (solo con un 200)."""
    code = response.status_code
    if code == 200:
        return ListenBrainzStatus.OK, None, response.body
    if code in rate_limited_codes:
        logger.warning("%s: limitado", service)
        return ListenBrainzStatus.RATE_LIMITED, _parse_retry_after(response.retry_after), None
    if code == 404:
        return ListenBrainzStatus.NOT_FOUND, None, None
    if code in (401, 403) and token_used:
        logger.warning("%s: token rechazado, status=%d", service, code)
        return ListenBrainzStatus.TOKEN_REJECTED, None, None
    logger.warning("%s: status inesperado=%d", service, code)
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

    Un vecino sin MBID o sin `score` numerico positivo invalida la respuesta entera: normalizar
    con un maximo que no se pudo leer bien daria pesos falsos. Uno cuyo nombre queda vacio o demasiado
    largo se salta, como las filas raras de los demas listados.
    """
    items = _load(body)
    if not isinstance(items, list):
        return None
    parsed: list[tuple[str, str, float]] = []
    highest = 0.0
    for item in items:
        if not isinstance(item, dict):
            return None
        mbid, score = item.get("artist_mbid"), item.get("score")
        if not isinstance(mbid, str) or not mbid:
            return None
        if isinstance(score, bool) or not isinstance(score, int | float):
            return None
        try:
            is_valid_score = math.isfinite(score) and score > 0
            weight = float(score)
        except OverflowError:
            # Un entero de mas de 308 digitos no cabe en un float.
            return None
        if not is_valid_score or not math.isfinite(weight):
            return None
        # El maximo cuenta tambien los vecinos que se saltan: el peso es relativo a la respuesta entera.
        highest = max(highest, weight)
        name = _clean_text(item.get("name"))
        if name is None:
            continue
        parsed.append((mbid, name, weight))
    if items and not parsed:
        return None
    if not parsed:
        return ()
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
        mbid, title = _normalized_mbid(item.get("recording_mbid")), _clean_text(item.get("recording_name"))
        if mbid is None or title is None:
            continue
        recordings.append(TopRecording(mbid, title, _length_ms(item.get("length")), rank=len(recordings) + 1))
    if items and not recordings:
        return None
    return tuple(recordings)


def _normalized_mbid(raw: object) -> str | None:
    """El MBID en minusculas y con guiones, o `None` si no es un UUID."""
    if not isinstance(raw, str):
        return None
    try:
        return str(uuid.UUID(raw.strip()))
    except ValueError:
        return None


def _require_mbid(raw: str) -> str:
    """Un MBID que va dentro de la ruta de la peticion: nada que no sea un UUID llega a la URL."""
    mbid = _normalized_mbid(raw)
    if mbid is None:
        raise ValueError("el MBID debe ser un UUID")
    return mbid


def _positive_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return min(value, MAX_INTEGER_COLUMN)
    return None


def _length_ms(value: object) -> int | None:
    """Duración en ms; `None` si no es positiva o es absurda (más de un día)."""
    length = _positive_int(value)
    if length is None or length > MAX_RECORDING_LENGTH_MS:
        return None
    return length


def _clean_text(value: object) -> str | None:
    """Texto externo apto para escribir: sin caracteres de control (NUL incluido, que PostgreSQL rechaza en
    `text`), controles bidi ni sustitutos sueltos, en NFC y recortado. `None` si no queda nada o si
    supera `MAX_EXTERNAL_TEXT_LENGTH`: un texto cortado cambiaria la clave normalizada, asi que se descarta.
    """
    if not isinstance(value, str):
        return None
    kept = "".join(_cleaned_char(char) for char in value)
    cleaned = unicodedata.normalize("NFC", kept).strip()
    if not cleaned or len(cleaned) > MAX_EXTERNAL_TEXT_LENGTH:
        return None
    return cleaned


def _cleaned_char(char: str) -> str:
    """El espacio en blanco de control pasa a espacio (la normalizacion de claves lo trata como tal); el resto
    de lo descartable desaparece.
    """
    category = unicodedata.category(char)
    if category == "Cc" and char.isspace():
        return " "
    if category in _DROPPED_CATEGORIES or char in _BIDI_OVERRIDE_CONTROLS:
        return ""
    return char


def _parse_artist_tags(body: bytes) -> tuple[ArtistTag, ...] | None:
    """Union de `genres` y `tags` sin repetir nombre (sin distinguir mayusculas); si un nombre esta en los
    dos, gana el recuento del genero, que es el curado. Se saltan entradas sin nombre o sin votos positivos.
    """
    document = _load(body)
    if not isinstance(document, dict):
        return None
    genres, tags = document.get("genres", []), document.get("tags", [])
    if not isinstance(genres, list) or not isinstance(tags, list):
        return None
    merged: dict[str, ArtistTag] = {}
    for entry in (*genres, *tags):
        if not isinstance(entry, dict):
            continue
        name, count = _clean_text(entry.get("name")), _positive_int(entry.get("count"))
        if name is None or count is None:
            continue
        merged.setdefault(name.casefold(), ArtistTag(name, count))
    return tuple(merged.values())


def _parse_tag_recordings(body: bytes, count: int) -> tuple[TagRecording, ...] | None:
    items = _load(body)
    if not isinstance(items, list):
        return None
    recordings: dict[str, TagRecording] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        mbid = _normalized_mbid(item.get("recording_mbid"))
        if mbid is None or mbid in recordings:
            continue
        recordings[mbid] = TagRecording(mbid, _positive_int(item.get("tag_count")))
        if len(recordings) >= count:
            break
    if items and not recordings:
        return None
    return tuple(recordings.values())


def _parse_recording_metadata(body: bytes, requested: set[str]) -> tuple[RecordingMetadata, ...] | None:
    """Metadatos de las grabaciones pedidas; se descarta la que no trae titulo."""
    document = _load(body)
    if not isinstance(document, dict):
        return None
    recordings: list[RecordingMetadata] = []
    for raw_mbid, entry in document.items():
        mbid = _normalized_mbid(raw_mbid)
        if mbid is None or mbid not in requested or not isinstance(entry, dict):
            continue
        recording, artist = entry.get("recording"), entry.get("artist")
        if not isinstance(recording, dict):
            continue
        title = _clean_text(recording.get("name"))
        if title is None:
            continue
        artist_name = _clean_text(artist.get("name")) if isinstance(artist, dict) else None
        recordings.append(RecordingMetadata(mbid, title, artist_name, _length_ms(recording.get("length"))))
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
