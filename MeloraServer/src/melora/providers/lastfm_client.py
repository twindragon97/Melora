"""Cliente de Last.fm para vincular una cuenta (M21 spec §2.4, ADR-0033).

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
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlencode

import httpx

from melora.platform.config import LastFmCredentials

API_URL = "https://ws.audioscrobbler.com/2.0/"
AUTHORIZE_URL = "https://www.last.fm/api/auth/"
# D-66: dónde revoca el usuario la aplicación en Last.fm (Settings, Applications).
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
# Ruta del *callback* público de §1.6 en este servidor; el router la usa para registrarse y el cliente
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


class LastFmErrorKind(StrEnum):
    NOT_YET_AUTHORIZED = "not_yet_authorized"
    TOKEN_INVALID = "token_invalid"
    INSTANCE_REJECTED = "instance_rejected"
    PERMANENT = "permanent"
    UNAVAILABLE = "unavailable"


class LastFmError(Exception):
    """Fallo de Last.fm. Sólo categoría y código: nunca URL, parámetros ni cuerpo."""

    def __init__(self, kind: LastFmErrorKind, code: int | None = None) -> None:
        self.kind = kind
        self.code = code
        suffix = f" (code {code})" if code is not None else ""
        super().__init__(f"lastfm {kind.value}{suffix}")


@dataclass(frozen=True)
class LastFmSession:
    session_key: str = field(repr=False)
    username: str = field(repr=False)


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

    def _call(self, method: str, extra: dict[str, str]) -> dict[str, object]:
        params = {"method": method, "api_key": self._credentials.api_key, **extra}
        params["api_sig"] = sign_params(params, self._credentials.shared_secret)
        params["format"] = "json"
        # POST con los parámetros en el cuerpo: httpx registra la URL de cada petición a INFO
        # y con GET llevaría la clave, el token y la firma al log.
        deadline = time.monotonic() + TOTAL_DEADLINE_SECONDS
        try:
            with self._http.stream("POST", API_URL, data=params, timeout=REQUEST_TIMEOUT) as response:
                status_code = response.status_code
                raw = _read_within_deadline(response.iter_bytes(), deadline)
        except httpx.HTTPError:
            # Sin `from`: el contexto de httpx puede llevar la URL con la firma y el token.
            raise LastFmError(LastFmErrorKind.UNAVAILABLE) from None
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        return _checked_body(method, status_code, body)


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
    if status_code != 200 or not isinstance(body, dict):
        raise LastFmError(LastFmErrorKind.UNAVAILABLE)
    return body


def _error_from_code(method: str, raw_code: object) -> LastFmError:
    code = raw_code if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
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
