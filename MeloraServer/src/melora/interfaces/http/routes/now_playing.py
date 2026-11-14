"""`POST /api/v1/me/now-playing` (M22 S10, spec m22 §2.4, ADR-0034 punto 2).

"Ahora suena" a Last.fm: efímero, sin reintento, sin escribir nada y sin esperar a Last.fm. La
ruta responde `204` tanto si lo envió a los hilos como si lo descartó (sin vínculo, `auth_error`,
pista oculta, puerta cerrada, intervalo de 2 s por usuario, hilos llenos): nada lo reintentaría,
así que no hay 429 ni distinción para el cliente. Sólo la base caída da 503.

**Privacidad.** Ni el id ni el nombre de la pista ni la `sk` llegan a un registro ni a una
excepción: una excepción de Last.fm sólo se registra por su clase.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Protocol

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.store import resolve_live_track_id
from melora.identity.lastfm_models import LastFmLinkStatus
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.listen_visibility import is_track_visible_to_user
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.lastfm.gate import CODE_RATE_LIMIT, CODE_SUSPENDED, LastFmGate
from melora.lastfm.scrobble_enqueue import _SELECT_NAMES
from melora.platform.config import LastFmCredentials
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.field_encryption import FieldRef, decrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import LastFmError

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/now-playing"
#: Separación mínima entre dos envíos del mismo usuario (spec §2.4).
MIN_INTERVAL_SECONDS = 2.0
#: Tope de usuarios recordados; al llegar se olvidan los que ya vencieron.
_MAX_TRACKED_USERS = 4096
#: Sólo estos dos códigos actúan sobre la puerta desde aquí; 10 y 13 no (ADR-0034 §6).
_GATE_CODES = frozenset({CODE_SUSPENDED, CODE_RATE_LIMIT})

_LINK_TABLE = "lastfm_link"
_SELECT_LINK = text(
    "SELECT status, session_key_ciphertext, session_key_key_version "
    "FROM lastfm_link WHERE user_id = :user_id"
)


class NowPlayingClient(Protocol):
    def update_now_playing(
        self, session_key: str, artist: str, track: str, album: str | None = None
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class _Prepared:
    # `repr=False`: nombres de pista y `sk` no deben salir en un traceback ni en un log.
    user_id: uuid.UUID
    session_key_ciphertext: bytes = field(repr=False)
    key_version: int
    artist: str = field(repr=False)
    track: str = field(repr=False)
    album: str | None = field(repr=False)


class NowPlayingService:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring_provider: Callable[[], Keyring],
        credentials_loader: Callable[[], LastFmCredentials | None],
        client_factory: Callable[[LastFmCredentials], NowPlayingClient],
        gate: LastFmGate,
        max_threads: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._keyring_provider = keyring_provider
        self._credentials_loader = credentials_loader
        self._client_factory = client_factory
        self._gate = gate
        self._max_threads = max_threads
        self._clock = clock
        self._executor = ThreadPoolExecutor(max_workers=max_threads, thread_name_prefix="nowplaying")
        self._last_attempt: dict[uuid.UUID, float] = {}
        self._in_flight = 0
        self._tasks: set[asyncio.Task[None]] = set()

    def shutdown(self) -> None:
        """Cancela lo pendiente y apaga el ejecutor sin esperar (como `LastFmLinkService.shutdown`)."""
        for task in self._tasks:
            task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def submit(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Envía si procede y descarta si no. Lanza sólo si la base no responde."""
        if self._credentials_loader() is None or not self._reserve(user_id):
            return
        handed_over = False
        try:
            if not (await self._gate.state()).now_playing_allowed:
                return
            prepared = await self._prepare(user_id, track_id)
            if prepared is None:
                return
            task = asyncio.get_running_loop().create_task(self._send(prepared))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            handed_over = True
        finally:
            if not handed_over:
                self._in_flight -= 1

    def _reserve(self, user_id: uuid.UUID) -> bool:
        """Intervalo por usuario y plaza de hilo, sin esperar ni tocar la base."""
        now = self._clock()
        last = self._last_attempt.get(user_id)
        if last is not None and now - last < MIN_INTERVAL_SECONDS:
            return False
        if self._in_flight >= self._max_threads:
            return False
        if len(self._last_attempt) >= _MAX_TRACKED_USERS:
            self._last_attempt = {
                key: stamp
                for key, stamp in self._last_attempt.items()
                if now - stamp < MIN_INTERVAL_SECONDS
            }
        self._last_attempt[user_id] = now
        self._in_flight += 1
        return True

    async def _prepare(self, user_id: uuid.UUID, track_id: uuid.UUID) -> _Prepared | None:
        async with self._engine.connect() as connection:
            link = (await connection.execute(_SELECT_LINK, {"user_id": user_id})).mappings().first()
            if link is None or link["status"] != LastFmLinkStatus.LINKED.value:
                return None
            # M24d: el cliente instalado puede mandar una pista fusionada; suena la vigente.
            track_id = await resolve_live_track_id(connection, track_id)
            if not await is_track_visible_to_user(connection, user_id, track_id):
                return None
            names = (await connection.execute(_SELECT_NAMES, {"track_id": track_id})).mappings().first()
        if names is None:
            return None
        return _Prepared(
            user_id=user_id,
            session_key_ciphertext=bytes(link["session_key_ciphertext"]),
            key_version=link["session_key_key_version"],
            artist=names["artist"],
            track=names["title"],
            album=names["album"],
        )

    async def _send(self, prepared: _Prepared) -> None:
        try:
            await self._send_to_lastfm(prepared)
        finally:
            self._in_flight -= 1

    async def _send_to_lastfm(self, prepared: _Prepared) -> None:
        credentials = self._credentials_loader()
        if credentials is None:
            return
        try:
            session_key = decrypt_field(
                self._keyring_provider(),
                KeyPurpose.USER_SECRETS,
                FieldRef(_LINK_TABLE, "session_key_ciphertext", str(prepared.user_id)),
                prepared.session_key_ciphertext,
                prepared.key_version,
            ).decode()
        except Exception as error:  # noqa: BLE001 - llavero roto incluido: "ahora suena" no tumba nada
            logger.error("lastfm.now_playing.decrypt_failed (%s)", type(error).__name__)
            return
        try:
            client = self._client_factory(credentials)
        except Exception as error:  # noqa: BLE001
            logger.error("lastfm.now_playing.client_failed (%s)", type(error).__name__)
            return
        try:
            await asyncio.get_running_loop().run_in_executor(
                self._executor,
                lambda: client.update_now_playing(
                    session_key, prepared.artist, prepared.track, prepared.album
                ),
            )
        except LastFmError as error:
            await self._settle(error)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - "ahora suena" nunca debe tumbar nada
            logger.warning("lastfm.now_playing.failed error=%s", type(error).__name__)

    async def _settle(self, error: LastFmError) -> None:
        if error.error_code not in _GATE_CODES:
            return
        try:
            await self._gate.record_auth_failure(error)
        except Exception:  # noqa: BLE001 - un fallo al anotar la puerta no debe propagarse
            logger.warning("lastfm.now_playing.gate_record_failed code=%s", error.error_code)


class NowPlayingBody(BaseModel):
    model_config = {"extra": "forbid"}

    track_id: uuid.UUID


def build_now_playing_router(service: NowPlayingService) -> APIRouter:
    router = APIRouter()

    @router.post(_PATH, include_in_schema=False, status_code=204, **requires_session_only())
    async def post_now_playing(
        request: Request,
        body: NowPlayingBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> Response:
        try:
            await service.submit(session.user_id, body.track_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            # `str(SQLAlchemyError)` incluye los parámetros, o sea el id de la pista.
            request_id = request_id_of(request)
            logger.error("me/now-playing: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return Response(status_code=204)

    return router
