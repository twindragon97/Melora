"""Cliente de Last.fm para vincular una cuenta.

Único módulo con los hosts de Last.fm y único que calcula `api_sig` (prueba A-L).
Sólo `auth.getToken` y `auth.getSession`; el scrobbling queda para otro milestone.

Seguridad: ni la `api_key`, ni el secreto, ni el token, ni la `sk` salen de aquí
por logs, excepciones o `repr`. Este módulo no registra nada: las excepciones
llevan la categoría y, como mucho, el código numérico de Last.fm. El cliente
`httpx` se inyecta y debe crearse con `follow_redirects=False` (ver
`build_lastfm_http_client`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlencode

import httpx

from melora.platform.config import LastFmCredentials

API_URL = "https://ws.audioscrobbler.com/2.0/"
AUTHORIZE_URL = "https://www.last.fm/api/auth/"
# Dónde revoca el usuario la aplicación en Last.fm (Settings, Applications).
MANAGE_APPS_URL = "https://www.last.fm/settings/applications"
# Por fase (conexión, escritura, lectura de un trozo, pool): no acota el total por sí solo.
# Antes de recibir las cabeceras sólo rigen las fases: conexión 3 + TLS 3 (httpcore pasa el mismo
# plazo de conexión a `start_tls`) + escritura 3 + lectura de cabeceras 3 = 12 s. El DNS no tiene
# tope en httpx, así que el tope duro de verdad lo pone `CALL_DEADLINE_SECONDS` del servicio.
REQUEST_TIMEOUT = httpx.Timeout(3.0)
# Plazo de una llamada, contado desde antes de abrir la conexión y comprobado al empezar a leer el
# cuerpo y tras cada trozo. Con cuerpo, el peor caso es este plazo + un trozo bloqueado de 3 s
# (11 s). Ambos peores casos (12 s y 11 s) quedan por debajo de los 15 s del servicio y de los 30 s
# de `idle_in_transaction_session_timeout` del turno.
TOTAL_DEADLINE_SECONDS = 8.0
_MAX_BODY_BYTES = 1_000_000
# Ruta del *callback* público en este servidor; el router la usa para registrarse y el cliente
# para componer `cb` a partir de `MELORA_PUBLIC_URL` (que es la URL base, con o sin subdirectorio).
CALLBACK_PATH = "/api/v1/integrations/lastfm/callback"

# Parámetros que el protocolo excluye de la firma.
_UNSIGNED_PARAMS = frozenset({"format", "callback"})

_NOT_YET_AUTHORIZED = frozenset({14})
# 4 autenticación fallida, 9 sesión inválida, 15 token caducado. El 15 es contradictorio en la
# documentación oficial: «not available for streaming» en /api/errorcodes, «token has expired» en
# auth.getSession; aquí se sigue la de auth.getSession.
_TOKEN_INVALID = frozenset({4, 9, 15})
# Con auth.getToken no hay token que invalidar: un 4 ahí es la clave de la instancia.
_INSTANCE_REJECTED_BY_METHOD = {"auth.getToken": frozenset({4})}
# 10 clave inválida, 13 firma inválida, 26 clave suspendida: fallo de la instancia.
_INSTANCE_REJECTED = frozenset({10, 13, 26})
# 2 servicio inválido, 3 método inválido, 5 formato inválido, 6 parámetros inválidos, 7 recurso
# inválido, 27 API retirada: reintentar no los arregla, así que no se aplazan.
_PERMANENT = frozenset({2, 3, 5, 6, 7, 27})
USER_AGENT = "Melora-Server (self-hosted music server)"

# Escrituras del worker: un plazo corto convertiría una respuesta lenta en
# `unconfirmed`, así que lectura 15 s y total 30 s. Now Playing se queda en los de auth.
WRITE_TIMEOUT = httpx.Timeout(3.0, read=15.0)
WRITE_TOTAL_DEADLINE_SECONDS = 30.0

_NOW_PLAYING_METHOD = "track.updateNowPlaying"
_WRITE_METHODS = frozenset({"track.scrobble", "track.love", "track.unlove", _NOW_PLAYING_METHOD})
# Con `sk`: 4 y 9 piden reautenticar; el 15 de auth.getSession aquí es un rechazo más.
_WRITE_SESSION_INVALID = frozenset({4, 9})
# 8 (fallo del backend) puede haber llegado a procesar el envío; 11 y 16 son «inténtalo luego»;
# 29 es el límite de peticiones. Ninguno es definitivo.
_WRITE_MAYBE_DELIVERED = frozenset({8})
_WRITE_TRANSIENT = frozenset({8, 11, 16, 29})
# Fallos de conexión: no salió ni un byte de la petición. `ConnectError` incluye DNS y TLS.
_NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

# Lecturas de señales: lista cerrada, y la misma holgura de plazos que las escrituras.
READ_METHODS = frozenset(
    {
        "user.getTopArtists",
        "user.getTopTracks",
        "user.getRecentTracks",
        "user.getLovedTracks",
        "artist.getSimilar",
        "artist.getTopTags",
        "track.getInfo",
        "artist.getTopTracks",
        "tag.getTopTracks",
    }
)
READ_TIMEOUT = httpx.Timeout(3.0, read=15.0)
READ_TOTAL_DEADLINE_SECONDS = 30.0
_READ_UNKNOWN_ENTITY_CODE = 6
_READ_RATE_LIMITED = frozenset({29})
_READ_INSTANCE_REJECTED = frozenset({10, 26})
_READ_TRANSIENT = frozenset({8, 11, 16})
# 33: Last.fm exige Pro al dueño de la clave para leer. Escribir love/unlove también lo da; scrobble
# y now playing siguen libres, así que ahí el 33 no se reinterpreta.
_PRO_REQUIRED_CODE = 33
_PRO_REQUIRED_WRITE_METHODS = frozenset({"track.love", "track.unlove"})

_MAX_LOGGED_MESSAGE_CHARS = 200
_OMITTED_MESSAGE = "<omitido>"
_DAILY_LIMIT_IGNORED_CODE = 5
_MAX_IGNORED_CODE = 2**31 - 1

logger = logging.getLogger(__name__)


class LastFmErrorKind(StrEnum):
    NOT_YET_AUTHORIZED = "not_yet_authorized"
    TOKEN_INVALID = "token_invalid"
    INSTANCE_REJECTED = "instance_rejected"
    PERMANENT = "permanent"
    UNAVAILABLE = "unavailable"
    PRO_REQUIRED = "pro_required"  # 33 en `track.love`/`track.unlove`: la clave de la instancia necesita Pro


class Delivery(StrEnum):
    """Si la petición pudo llegar a Last.fm. Ante la duda, `MAYBE_DELIVERED`:
    un error aquí pierde un scrobble, no lo duplica."""

    NOT_SENT = "not_sent"
    REJECTED = "rejected"
    MAYBE_DELIVERED = "maybe_delivered"


class LastFmError(Exception):
    """Fallo de Last.fm. Sólo categoría, entrega y `error_code`: nunca URL, parámetros ni cuerpo."""

    def __init__(
        self,
        kind: LastFmErrorKind,
        error_code: int | None = None,
        delivery: Delivery = Delivery.MAYBE_DELIVERED,
    ) -> None:
        self.kind = kind
        self.error_code = error_code
        self.delivery = delivery
        suffix = f" (code {error_code})" if error_code is not None else ""
        super().__init__(f"lastfm {kind.value}{suffix}")

    @property
    def code(self) -> int | None:
        # Alias de `error_code`, que es lo que lee `link_service`.
        return self.error_code


class LastFmReadErrorKind(StrEnum):
    UNKNOWN_USER = "unknown_user"  # `user.*` con error 6
    UNKNOWN_ENTITY = "unknown_entity"  # `artist.*`, `track.*` o `tag.*` con error 6
    RATE_LIMITED = "rate_limited"  # 29: el pacer reduce su tasa
    TRANSIENT = "transient"  # 8, 11, 16, red, plazo, 5xx
    INSTANCE_REJECTED = "instance_rejected"  # 10, 26: clave de la instancia
    PRO_REQUIRED = "pro_required"  # 33: el dueño de la clave de la instancia no tiene Pro
    UNREADABLE = "unreadable"  # 4, 9, 13, 17 y cualquier otro entero
    MALFORMED = "malformed"  # cuerpo no JSON o `error` que no es entero


class LastFmReadError(Exception):
    """Fallo de una lectura. Sólo categoría, método y código: nunca URL, parámetros ni cuerpo."""

    def __init__(
        self, kind: LastFmReadErrorKind, method: str, error_code: int | None = None
    ) -> None:
        self.kind = kind
        self.method = method
        self.error_code = error_code
        suffix = f" (code {error_code})" if error_code is not None else ""
        super().__init__(f"lastfm read {method} {kind.value}{suffix}")


@dataclass(frozen=True)
class LastFmSession:
    session_key: str = field(repr=False)
    username: str = field(repr=False)


@dataclass(frozen=True)
class ScrobbleEntry:
    """Una escucha a enviar. `timestamp` es el instante de inicio, en segundos UTC."""

    artist: str = field(repr=False)
    track: str = field(repr=False)
    timestamp: int
    album: str | None = field(default=None, repr=False)
    duration_seconds: int | None = None


class ScrobbleStatus(StrEnum):
    ACCEPTED = "accepted"
    IGNORED = "ignored"
    DAILY_LIMIT = "daily_limit"  # `ignored_code` 5
    UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True)
class ScrobbleResult:
    timestamp: str
    status: ScrobbleStatus
    ignored_code: int | None = None


def build_lastfm_http_client() -> httpx.Client:
    # Last.fm pide un User-Agent identificable en todas las peticiones.
    return httpx.Client(
        timeout=REQUEST_TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    )


def sign_params(params: dict[str, str], shared_secret: str) -> str:
    """`api_sig`: MD5 de `clave+valor` ordenados por clave, más el secreto (sin `format` ni `callback`)."""
    payload = "".join(
        f"{key}{params[key]}" for key in sorted(params) if key not in _UNSIGNED_PARAMS
    )
    return hashlib.md5((payload + shared_secret).encode("utf-8")).hexdigest()  # noqa: S324 - lo exige el protocolo


class LastFmClient:
    def __init__(
        self,
        credentials: LastFmCredentials,
        http_client: httpx.Client,
        public_url: str | None = None,
    ) -> None:
        self._credentials = credentials
        self._http = http_client
        self._public_url = public_url

    def __repr__(self) -> str:
        return "LastFmClient()"

    def get_token(self) -> str:
        body = self._call("auth.getToken", {})
        token = body.get("token")
        if not isinstance(token, str) or not token:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE)
        return token

    def get_session(self, token: str) -> LastFmSession:
        body = self._call("auth.getSession", {"token": token})
        session = body.get("session")
        if not isinstance(session, dict):
            raise LastFmError(LastFmErrorKind.UNAVAILABLE)
        session_key = session.get("key")
        username = session.get("name")
        if not isinstance(session_key, str) or not session_key:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE)
        if not isinstance(username, str) or not username:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE)
        return LastFmSession(session_key=session_key, username=username)

    def authorize_url(self, token: str) -> str:
        query: dict[str, str] = {"api_key": self._credentials.api_key, "token": token}
        if self._public_url:
            query["cb"] = self._public_url.rstrip("/") + CALLBACK_PATH
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def scrobble(self, session_key: str, entries: list[ScrobbleEntry]) -> list[ScrobbleResult]:
        """Envía un lote. Devuelve un resultado por entrada, en el orden de `entries`.

        Lanza `LastFmError` si Last.fm contesta con un error o la llamada falla. `chosenByUser` y
        `albumArtist` no se envían.
        """
        extra: dict[str, str] = {}
        for index, entry in enumerate(entries):
            extra[f"artist[{index}]"] = entry.artist
            extra[f"track[{index}]"] = entry.track
            extra[f"timestamp[{index}]"] = str(entry.timestamp)
            if entry.album:
                extra[f"album[{index}]"] = entry.album
            if entry.duration_seconds is not None:
                extra[f"duration[{index}]"] = str(entry.duration_seconds)
        body = self._call(
            "track.scrobble",
            extra,
            sk=session_key,
            timeout=WRITE_TIMEOUT,
            total_deadline_seconds=WRITE_TOTAL_DEADLINE_SECONDS,
        )
        return parse_scrobble_response(body, [str(entry.timestamp) for entry in entries])

    def update_now_playing(
        self,
        session_key: str,
        artist: str,
        track: str,
        album: str | None = None,
        duration_seconds: int | None = None,
    ) -> None:
        extra = {"artist": artist, "track": track}
        if album:
            extra["album"] = album
        if duration_seconds is not None:
            extra["duration"] = str(duration_seconds)
        self._call(_NOW_PLAYING_METHOD, extra, sk=session_key)

    def love(self, session_key: str, artist: str, track: str) -> None:
        self._write_love("track.love", session_key, artist, track)

    def unlove(self, session_key: str, artist: str, track: str) -> None:
        self._write_love("track.unlove", session_key, artist, track)

    def _write_love(self, method: str, session_key: str, artist: str, track: str) -> None:
        self._call(
            method,
            {"artist": artist, "track": track},
            sk=session_key,
            timeout=WRITE_TIMEOUT,
            total_deadline_seconds=WRITE_TOTAL_DEADLINE_SECONDS,
        )

    def read(self, method: str, params: dict[str, str]) -> dict[str, object]:
        """Lectura pública: POST sin `api_sig` ni `sk`, `api_key` y parámetros en el cuerpo.

        POST y no GET para que la clave no llegue a la URL que httpx registra. Devuelve el JSON o
        lanza `LastFmReadError`; un 200 con `error` en el cuerpo es un error, nunca un vacío.
        """
        if method not in READ_METHODS:
            raise ValueError("método de lectura no permitido")
        # Un parámetro vacío no sale: Last.fm lo contesta con un 6 que no distingue nada.
        sent = {key: value for key, value in params.items() if value}
        # Al final, para que un parámetro de quien llama no pueda pisar `method` (saltándose `READ_METHODS`) ni `api_key`.
        sent = {**sent, "method": method, "api_key": self._credentials.api_key, "format": "json"}
        deadline = time.monotonic() + READ_TOTAL_DEADLINE_SECONDS
        try:
            with self._http.stream("POST", API_URL, data=sent, timeout=READ_TIMEOUT) as response:
                status_code = response.status_code
                raw = _read_within_deadline(response.iter_bytes(), deadline)
        except Exception as error:  # noqa: BLE001 - sin `from`: el contexto de httpx puede llevar la URL
            # El tipo se registra (nunca el mensaje); un defecto de programación no pasa en silencio.
            logger.warning("lastfm.read_failed method=%s (%s)", method, type(error).__name__)
            raise LastFmReadError(LastFmReadErrorKind.TRANSIENT, method) from None
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        # El `error` del cuerpo manda sobre el HTTP: un usuario inexistente es 404 y un artista, 200.
        if isinstance(body, dict) and "error" in body:
            raise _read_error_from_code(method, body["error"])
        if status_code >= 500:
            raise LastFmReadError(LastFmReadErrorKind.TRANSIENT, method)
        if status_code != 200 or not isinstance(body, dict):
            raise LastFmReadError(LastFmReadErrorKind.MALFORMED, method)
        return body

    def _call(
        self,
        method: str,
        extra: dict[str, str],
        *,
        sk: str | None = None,
        timeout: httpx.Timeout | None = None,
        total_deadline_seconds: float | None = None,
    ) -> dict[str, object]:
        # Los plazos por defecto se leen aquí, no al definir la función, para que sigan siendo
        # configurables (las pruebas los sustituyen).
        timeout = REQUEST_TIMEOUT if timeout is None else timeout
        if total_deadline_seconds is None:
            total_deadline_seconds = TOTAL_DEADLINE_SECONDS
        params = {"method": method, "api_key": self._credentials.api_key, **extra}
        if sk is not None:
            params["sk"] = sk
        params["api_sig"] = sign_params(params, self._credentials.shared_secret)
        params["format"] = "json"
        # POST con los parámetros en el cuerpo: httpx registra la URL de cada petición a INFO
        # y con GET llevaría la clave, el token y la firma al log.
        deadline = time.monotonic() + total_deadline_seconds
        try:
            with self._http.stream("POST", API_URL, data=params, timeout=timeout) as response:
                status_code = response.status_code
                raw = _read_within_deadline(response.iter_bytes(), deadline)
        except LastFmError:
            raise
        except _NOT_SENT_ERRORS:
            # Sin `from`: el contexto de httpx puede llevar la URL con la firma y el token.
            raise LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.NOT_SENT) from None
        except Exception:  # noqa: BLE001 - clase no prevista: pudo haber llegado
            raise LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.MAYBE_DELIVERED) from None
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        try:
            return _checked_body(method, status_code, body)
        except LastFmError as error:
            if method in _WRITE_METHODS:
                _log_write_failure(method, error, body, params)
            raise


def _log_write_failure(method: str, error: LastFmError, body: object, sent: dict[str, str]) -> None:
    # Nunca la petición, la `sk` ni `api_sig`; el `message` sólo si no repite nada de lo enviado.
    if method == _NOW_PLAYING_METHOD:
        # Now Playing dice qué suena: ni el texto de Last.fm (puede repetir artista o pista).
        logger.warning("lastfm.write_failed method=%s error_code=%s", method, error.error_code)
        return
    message = body.get("message") if isinstance(body, dict) else None
    logger.warning(
        "lastfm.write_failed method=%s error_code=%s delivery=%s message=%s",
        method,
        error.error_code,
        error.delivery.value,
        _loggable_message(message, sent),
    )


def _loggable_message(message: object, sent: dict[str, str]) -> str | None:
    if not isinstance(message, str):
        return None
    if any(value and value in message for value in sent.values()):
        return _OMITTED_MESSAGE
    # Sin caracteres de control: un tercero no debe poder inyectar líneas en el registro.
    return "".join(char for char in message[:_MAX_LOGGED_MESSAGE_CHARS] if char.isprintable())


def _read_within_deadline(chunks_in: Iterator[bytes], deadline: float) -> bytes:
    if time.monotonic() > deadline:
        raise LastFmError(LastFmErrorKind.UNAVAILABLE)
    chunks: list[bytes] = []
    size = 0
    for chunk in chunks_in:
        size += len(chunk)
        if size > _MAX_BODY_BYTES or time.monotonic() > deadline:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE)
        chunks.append(chunk)
    return b"".join(chunks)


def _checked_body(method: str, status_code: int, body: object) -> dict[str, object]:
    # Last.fm contesta los errores con HTTP 400 y cuerpo JSON: se decide por el código, no por el
    # estado. Un no 200 sin código legible puede ser una caída y sigue siendo UNAVAILABLE.
    if isinstance(body, dict) and "error" in body:
        raise _error_from_code(method, body["error"])
    if status_code == 400 and method in _WRITE_METHODS:
        # HTTP 400 sin código legible: Last.fm lo rechazó.
        raise LastFmError(LastFmErrorKind.PERMANENT, None, Delivery.REJECTED)
    if status_code != 200 or not isinstance(body, dict):
        raise LastFmError(LastFmErrorKind.UNAVAILABLE)
    return body


def _error_from_code(method: str, raw_error_code: object) -> LastFmError:
    error_code = (
        raw_error_code
        if isinstance(raw_error_code, int) and not isinstance(raw_error_code, bool)
        else None
    )
    if method in _WRITE_METHODS:
        return _write_error_from_code(method, error_code)
    error = _auth_error_from_code(method, error_code)
    if error_code is not None:
        error.delivery = Delivery.REJECTED
    return error


def _read_error_from_code(method: str, raw_error_code: object) -> LastFmReadError:
    # Tabla propia de lectura: ninguna lectura prueba nada sobre el vínculo del usuario.
    if not isinstance(raw_error_code, int) or isinstance(raw_error_code, bool):
        return LastFmReadError(LastFmReadErrorKind.MALFORMED, method)
    if raw_error_code == _READ_UNKNOWN_ENTITY_CODE:
        # Por código y método, no por el texto.
        if method.startswith("user."):
            return LastFmReadError(LastFmReadErrorKind.UNKNOWN_USER, method, raw_error_code)
        if method.startswith(("artist.", "track.", "tag.")):
            return LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, method, raw_error_code)
    if raw_error_code == _PRO_REQUIRED_CODE:
        return LastFmReadError(LastFmReadErrorKind.PRO_REQUIRED, method, raw_error_code)
    if raw_error_code in _READ_RATE_LIMITED:
        return LastFmReadError(LastFmReadErrorKind.RATE_LIMITED, method, raw_error_code)
    if raw_error_code in _READ_INSTANCE_REJECTED:
        return LastFmReadError(LastFmReadErrorKind.INSTANCE_REJECTED, method, raw_error_code)
    if raw_error_code in _READ_TRANSIENT:
        return LastFmReadError(LastFmReadErrorKind.TRANSIENT, method, raw_error_code)
    return LastFmReadError(LastFmReadErrorKind.UNREADABLE, method, raw_error_code)


def _write_error_from_code(method: str, error_code: int | None) -> LastFmError:
    # `error` no entero: no se sabe qué pasó, así que pudo llegar.
    if error_code is None:
        return LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.MAYBE_DELIVERED)
    if error_code == _PRO_REQUIRED_CODE and method in _PRO_REQUIRED_WRITE_METHODS:
        return LastFmError(LastFmErrorKind.PRO_REQUIRED, error_code, Delivery.NOT_SENT)
    delivery = Delivery.MAYBE_DELIVERED if error_code in _WRITE_MAYBE_DELIVERED else Delivery.REJECTED
    if error_code in _WRITE_SESSION_INVALID:
        return LastFmError(LastFmErrorKind.TOKEN_INVALID, error_code, delivery)
    if error_code in _INSTANCE_REJECTED:
        return LastFmError(LastFmErrorKind.INSTANCE_REJECTED, error_code, delivery)
    if error_code in _WRITE_TRANSIENT:
        return LastFmError(LastFmErrorKind.UNAVAILABLE, error_code, delivery)
    # 2, 3, 5, 6, 7, 15, 27 y cualquier otro entero: `dropped(rejected)`.
    return LastFmError(LastFmErrorKind.PERMANENT, error_code, delivery)


def _auth_error_from_code(method: str, code: int | None) -> LastFmError:
    if code in _NOT_YET_AUTHORIZED:
        return LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, code)
    if code in _INSTANCE_REJECTED_BY_METHOD.get(method, frozenset()):
        return LastFmError(LastFmErrorKind.INSTANCE_REJECTED, code)
    if code in _PERMANENT:
        return LastFmError(LastFmErrorKind.PERMANENT, code)
    if code in _TOKEN_INVALID:
        return LastFmError(LastFmErrorKind.TOKEN_INVALID, code)
    if code in _INSTANCE_REJECTED:
        return LastFmError(LastFmErrorKind.INSTANCE_REJECTED, code)
    return LastFmError(LastFmErrorKind.UNAVAILABLE, code)


def parse_scrobble_response(body: object, sent_timestamps: list[str]) -> list[ScrobbleResult]:
    """Casa la respuesta de `track.scrobble` con lo enviado, por `timestamp` y nunca por posición.

    No lanza: lo que no se entiende deja todo el lote `unconfirmed`, que nunca se
    reenvía solo. La respuesta no viene en el orden enviado.
    """
    try:
        results = _match_scrobble_entries(body, sent_timestamps)
    except Exception:  # noqa: BLE001 - cualquier excepción del parser es `unconfirmed`, nunca reintento
        results = None
    if results is None:
        return [ScrobbleResult(timestamp, ScrobbleStatus.UNCONFIRMED) for timestamp in sent_timestamps]
    return results


def _match_scrobble_entries(body: object, sent_timestamps: list[str]) -> list[ScrobbleResult] | None:
    if not isinstance(body, dict) or "error" in body:
        return None
    scrobbles = body.get("scrobbles")
    if not isinstance(scrobbles, dict):
        return None
    attributes = scrobbles.get("@attr")
    raw_entries = scrobbles.get("scrobble")
    if not isinstance(attributes, dict) or raw_entries is None:
        return None
    if isinstance(raw_entries, dict):
        raw_entries = [raw_entries]
    if not isinstance(raw_entries, list) or not all(isinstance(item, dict) for item in raw_entries):
        return None

    accepted = _decimal_integer(attributes.get("accepted"))
    ignored = _decimal_integer(attributes.get("ignored"))
    if accepted is None or ignored is None or accepted + ignored != len(sent_timestamps):
        return None
    entries = [(_entry_timestamp(item), _entry_ignored_code(item)) for item in raw_entries]
    accepted_entries = sum(1 for _, ignored_code in entries if ignored_code == 0)
    ignored_entries = sum(1 for _, ignored_code in entries if ignored_code not in (None, 0))
    if accepted_entries != accepted or ignored_entries != ignored:
        return None

    results: list[ScrobbleResult] = []
    for timestamp in sent_timestamps:
        matches = [ignored_code for entry_timestamp, ignored_code in entries if entry_timestamp == timestamp]
        results.append(
            _result_for(timestamp, matches[0])
            if len(matches) == 1 and matches[0] is not None
            else ScrobbleResult(timestamp, ScrobbleStatus.UNCONFIRMED)
        )
    return results


def _result_for(timestamp: str, ignored_code: int) -> ScrobbleResult:
    if ignored_code == 0:
        return ScrobbleResult(timestamp, ScrobbleStatus.ACCEPTED, 0)
    if ignored_code == _DAILY_LIMIT_IGNORED_CODE:
        return ScrobbleResult(timestamp, ScrobbleStatus.DAILY_LIMIT, ignored_code)
    # Un código desconocido es una escucha ignorada, sin romper.
    return ScrobbleResult(timestamp, ScrobbleStatus.IGNORED, ignored_code)


def _entry_timestamp(entry: dict[str, object]) -> str | None:
    timestamp = entry.get("timestamp")
    return timestamp if isinstance(timestamp, str) else None


def _entry_ignored_code(entry: dict[str, object]) -> int | None:
    message = entry.get("ignoredMessage")
    code = _decimal_integer(message.get("code")) if isinstance(message, dict) else None
    # El CHECK de `scrobble_outbox.ignored_code` es `>= 1` sobre int4: un código fuera de ese
    # rango rompería la transacción de `apply_plan` entera, así que cuenta como «sin confirmar».
    if code is not None and not 0 <= code <= _MAX_IGNORED_CODE:
        return None
    return code


def _decimal_integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return None
