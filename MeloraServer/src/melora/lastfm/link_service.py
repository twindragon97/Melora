"""Servicio de vinculación con Last.fm.

Orquesta el cliente de Last.fm (síncrono, se llama con `asyncio.to_thread`), el almacén y el
cifrado de campos. Reglas que conviene tener a la vista:

- Un único estado con todas las claves siempre; el tipo lo da `state`.
- La `sk` y el token sólo se guardan cifrados (`k_user_secrets`, AAD con el `user_id`).
- Confirmar bloquea la fila pendiente; quien no la consigue no llama a Last.fm.
- Si la cuenta de Last.fm ya es de otro usuario del servidor, la `sk` se descarta y el
  error no dice de quién.
- Ni el token ni la `sk` ni el nombre de Last.fm llegan a un log.

`on_changed(user_id, hint)` se llama tras confirmar cada cambio (`pending`,
`linked`, `failed`, `unlinked`). El sondeo y el *callback* deben usar `confirm_pending`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, TypeVar

from melora.identity.lastfm_models import LastFmLinkStatus, LastFmPendingOutcome
from melora.lastfm.gate import LastFmGate
from melora.lastfm.loved_sync_status import REASON_LASTFM_PRO_REQUIRED, LovedSyncStatus
from melora.lastfm.link_store import (
    AttendStatus,
    LastFmLinkStore,
    LinkSnapshot,
    PublishedReadiness,
    RetryRefusal,
    ScrobblingCounts,
    SyncNowRefusal,
)
from melora.platform.config import (
    LASTFM_API_KEY_ENV,
    LASTFM_SHARED_SECRET_ENV,
    PUBLIC_URL_ENV,
    LastFmCredentials,
)
from melora.platform.field_encryption import (
    FieldDecryptionError,
    FieldRef,
    decrypt_field,
    encrypt_field,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import (
    MANAGE_APPS_URL,
    Delivery,
    LastFmError,
    LastFmErrorKind,
    LastFmSession,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: Cuánto espera el sondeo tras un 14 (aún sin autorizar) cuando el pendiente ya no es reciente.
POLL_INTERVAL_SECONDS = 30
#: Mientras el pendiente es reciente se pregunta más a menudo: en escritorio Last.fm no redirige al
#: navegador y el sondeo es la única vía de vinculación. Una llamada cada 5 s por pendiente
#: queda muy por debajo del límite de Last.fm (unas 5 por segundo y clave).
FAST_POLL_INTERVAL_SECONDS = 5
#: Cuánto dura "reciente" desde la creación del pendiente.
FAST_POLL_WINDOW_SECONDS = 5 * 60
#: Cuánto se aplaza un pendiente cuando Last.fm no responde: sin esto el worker lo reintenta cada 5 s.
UNAVAILABLE_BACKOFF_SECONDS = 60
#: Plazo de la llamada a Last.fm una vez con plaza. Junto a `SLOT_WAIT_SECONDS` debe quedar por debajo
#: de los 30 s de `idle_in_transaction_session_timeout` del turno, o la sesión muere tras un `getSession`.
CALL_DEADLINE_SECONDS = 15.0
#: Tope de la espera de plaza; vencer es `UNAVAILABLE` sin haber llamado a Last.fm.
SLOT_WAIT_SECONDS = 10.0
#: Llamadas simultáneas a Last.fm desde este proceso: que no ocupen los hilos por defecto de `to_thread`.
MAX_CONCURRENT_LASTFM_CALLS = 4

#: Forma que admite el *callback*; lo demás ni se busca en la base.
_CALLBACK_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9]{1,64}")

_PENDING_TABLE = "lastfm_link_pending"
_LINK_TABLE = "lastfm_link"

STATE_NOT_CONFIGURED = "not_configured"
STATE_NOT_LINKED = "not_linked"
STATE_PENDING = "pending"

#: Lo publicado se sirve tal cual; `ready` sólo se publica con un mix.
PERSONALIZATION_INSUFFICIENT = "insufficient"
REASON_NOT_LINKED = "not_linked"
REASON_INSUFFICIENT_SIGNALS = "insufficient_signals"

#: Pistas del evento `account.link_changed`.
HINT_PENDING = "pending"
HINT_LINKED = "linked"
HINT_FAILED = "failed"
HINT_UNLINKED = "unlinked"


FEATURE_LINK = "lastfm.link"
FEATURE_CALLBACK = "lastfm.callback"


def lastfm_server_features(
    credentials: LastFmCredentials | None, public_url: str | None
) -> tuple[str, ...]:
    """Capacidades del handshake: `link` con credenciales; `callback` si además hay URL pública."""
    if credentials is None:
        return ()
    return (FEATURE_LINK, FEATURE_CALLBACK) if public_url is not None else (FEATURE_LINK,)


class LastFmGateway(Protocol):
    def get_token(self) -> str: ...
    def get_session(self, token: str) -> LastFmSession: ...
    def authorize_url(self, token: str) -> str: ...


class LastFmNotConfiguredError(Exception):
    """La instancia no tiene credenciales de Last.fm (409 `lastfm_not_configured`)."""


class LastFmAlreadyLinkedError(Exception):
    """El usuario ya tiene un vínculo en `linked` (409 `lastfm_already_linked`)."""


class LastFmNoPendingError(Exception):
    """No hay pendiente vivo (404 `lastfm_no_pending`)."""


class LastFmUnavailableError(Exception):
    """Last.fm no responde o falla de forma reintentable (502 `lastfm_unavailable`)."""


class LastFmNotLinkedError(Exception):
    """No hay vínculo (409 `lastfm_not_linked`)."""


class LovedSyncNowLimitedError(Exception):
    """Ya se aceptó una «Sync now» hace menos de 5 min."""

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(retry_after_s)
        self.retry_after_s = retry_after_s


class LastFmAuthErrorError(Exception):
    """El vínculo está en `auth_error` (409 `lastfm_auth_error`)."""


class LastFmInstanceRejectedError(Exception):
    """Last.fm rechaza la clave de esta instancia (502 `lastfm_instance_rejected`)."""


@dataclass(frozen=True, slots=True)
class PendingView:
    authorize_url: str
    expires_at: datetime
    callback_available: bool


@dataclass(frozen=True, slots=True)
class PersonalizationView:
    state: str
    reason_code: str
    evaluated_at: datetime | None


def personalization_of(
    link_present: bool, readiness: PublishedReadiness | None, *, pro_required: bool = False
) -> PersonalizationView:
    """Sin vínculo `not_linked`; con vínculo y sin fila `insufficient_signals`; si no, lo publicado.

    Lo publicado `insufficient` con la clave en Pro requerido se sirve con `lastfm_pro_required`: se deriva
    al servir porque el CHECK de la columna no admite el valor y el estado guardado no cambia.
    """
    if not link_present:
        return PersonalizationView(PERSONALIZATION_INSUFFICIENT, REASON_NOT_LINKED, None)
    if readiness is None:
        return PersonalizationView(PERSONALIZATION_INSUFFICIENT, REASON_INSUFFICIENT_SIGNALS, None)
    if pro_required and readiness.state == PERSONALIZATION_INSUFFICIENT:
        return PersonalizationView(readiness.state, REASON_LASTFM_PRO_REQUIRED, readiness.evaluated_at)
    return PersonalizationView(readiness.state, readiness.reason_code, readiness.evaluated_at)


@dataclass(frozen=True, slots=True)
class LinkStateView:
    """El recurso de estado del vínculo; las claves que no aplican van a `None`."""

    state: str
    username: str | None
    linked_at: datetime | None
    pending: PendingView | None
    last_failure: str | None
    instance_configured: bool
    missing_settings: tuple[str, ...] | None
    #: Recuentos de scrobbling; `None` salvo con `linked` y `auth_error`.
    scrobbling: ScrobblingCounts | None = None
    #: Siempre presente.
    personalization: PersonalizationView = PersonalizationView(
        PERSONALIZATION_INSUFFICIENT, REASON_NOT_LINKED, None
    )
    #: `None` sin vínculo.
    loved_sync: LovedSyncStatus | None = None
    #: La clave de la instancia necesita Last.fm Pro.
    pro_required: bool = False


class LastFmLinkService:
    def __init__(
        self,
        store: LastFmLinkStore,
        keyring_provider: Callable[[], Keyring],
        credentials_loader: Callable[[], LastFmCredentials | None],
        public_url_loader: Callable[[], str | None],
        gateway_factory: Callable[[LastFmCredentials, str | None], LastFmGateway],
        on_changed: Callable[[uuid.UUID, str], Awaitable[None]] | None = None,
        gate: LastFmGate | None = None,
        on_scrobbles_changed: Callable[[uuid.UUID], Awaitable[None]] | None = None,
        on_loved_sync_changed: Callable[[uuid.UUID], Awaitable[None]] | None = None,
    ) -> None:
        self._store = store
        self._on_scrobbles_changed = on_scrobbles_changed
        self._on_loved_sync_changed = on_loved_sync_changed
        self._gate = gate
        self._keyring_provider = keyring_provider
        self._credentials_loader = credentials_loader
        self._public_url_loader = public_url_loader
        self._gateway_factory = gateway_factory
        self._on_changed = on_changed
        self._lastfm_slots = asyncio.Semaphore(MAX_CONCURRENT_LASTFM_CALLS)
        # Ejecutor propio: en el worker el por defecto lo comparten las descargas, y una llamada a
        # Last.fm esperando hilo gastaría el plazo del servicio sin gastar el del cliente (que nace al
        # arrancar el hilo), perdiendo una `sk` ya concedida. El semáforo limita a
        # `MAX_CONCURRENT_LASTFM_CALLS` y la plaza se libera al acabar el hilo, así que aquí nunca hay cola.
        self._executor = ThreadPoolExecutor(
            max_workers=MAX_CONCURRENT_LASTFM_CALLS, thread_name_prefix="lastfm"
        )

    def shutdown(self) -> None:
        """Apaga el ejecutor sin esperar.

        `wait=False` sólo evita bloquear el lifespan o el `finally` del worker. La salida del proceso
        sí espera a un hilo colgado, porque `concurrent.futures.thread` une los hilos de cualquier
        `ThreadPoolExecutor` al salir el intérprete. Esa espera queda acotada por los plazos de httpx
        (~12 s), salvo el DNS; en Docker la corta además la gracia de parada.
        """
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def read_state(
        self, user_id: uuid.UUID, *, include_missing_settings: bool
    ) -> LinkStateView:
        pro_required = await self._is_pro_required()
        snapshot = await self._store.load_snapshot(user_id, pro_required=pro_required)
        return self._view_of(user_id, snapshot, include_missing_settings, pro_required=pro_required)

    async def _is_pro_required(self) -> bool:
        return self._gate is not None and (await self._gate.state()).pro_required

    async def start(
        self, user_id: uuid.UUID, *, include_missing_settings: bool
    ) -> LinkStateView:
        gateway = self._gateway_or_raise()
        snapshot = await self._store.load_snapshot(user_id)
        if snapshot.link is not None and snapshot.link.status is LastFmLinkStatus.LINKED:
            raise LastFmAlreadyLinkedError
        token = await self._call(gateway.get_token)
        ciphertext, key_version = encrypt_field(
            self._keyring_provider(), KeyPurpose.USER_SECRETS, _pending_ref(user_id), token.encode()
        )
        token_hash = hashlib.sha256(token.encode()).digest()
        if not await self._store.replace_pending(user_id, token_hash, ciphertext, key_version):
            raise LastFmAlreadyLinkedError
        await self._announce(user_id, HINT_PENDING)
        return await self.read_state(user_id, include_missing_settings=include_missing_settings)

    async def confirm(
        self, user_id: uuid.UUID, session_id: uuid.UUID | None, *, include_missing_settings: bool
    ) -> LinkStateView:
        """«Ya he autorizado». Devuelve el estado resultante."""
        gateway = self._gateway_or_raise()
        hint = await self.confirm_pending(user_id, session_id, gateway)
        if hint is not None:
            await self._announce(user_id, hint)
        return await self.read_state(user_id, include_missing_settings=include_missing_settings)

    async def confirm_pending(
        self, user_id: uuid.UUID, session_id: uuid.UUID | None, gateway: LastFmGateway
    ) -> str | None:
        """Confirma el pendiente de un usuario. Devuelve la pista del evento, o `None` si no cambió nada.

        Lo reutilizan el botón (aquí), el *callback* y el sondeo. Lanza `LastFmNoPendingError`
        sin pendiente vivo y `LastFmUnavailableError` si Last.fm falla de forma reintentable (el pendiente
        se conserva). Si otro proceso lo está atendiendo, no llama a Last.fm y devuelve `None`.
        """
        linked = False
        async with self._store.attend_pending(user_id, session_id) as turn:
            if turn.status is AttendStatus.NO_PENDING:
                raise LastFmNoPendingError
            if turn.status is AttendStatus.BUSY:
                return None
            assert turn.token_ciphertext is not None and turn.token_key_version is not None
            # Antes de canjear: el token se gasta al canjearse y, si faltaran las claves después, el
            # reintento ya no podría. Sin ellas no se llama a Last.fm y el pendiente se conserva. El HTTP
            # con las claves tomadas sólo bloquea a este usuario y a la purga de instancia.
            if not await turn.take_user_locks():
                raise DatabaseUnavailableError(
                    "No se pudieron tomar las claves de personalización para confirmar el vínculo de Last.fm."
                )
            try:
                token = self._decrypt(
                    turn.token_ciphertext, turn.token_key_version, _pending_ref(user_id)
                ).decode()
            except FieldDecryptionError:
                # Ya registrado por `_decrypt`. Lanzar desharía el turno y el sondeo reintentaría cada 5 s
                # durante una hora algo que no puede mejorar: se cierra como fallo del proveedor.
                await turn.fail(LastFmPendingOutcome.PROVIDER_ERROR)
                return HINT_FAILED
            try:
                session = await self._call_lastfm(gateway.get_session, token)
            except LastFmError as error:
                if error.kind is not LastFmErrorKind.UNAVAILABLE:
                    return await self._settle_failure(turn, error)
                # Se aplaza y se confirma ANTES de propagar: lanzar dentro del `async with` desharía
                # la transacción y el worker volvería a llamar cada 5 s durante la caída.
                await turn.postpone(UNAVAILABLE_BACKOFF_SECONDS)
            else:
                ciphertext, key_version = encrypt_field(
                    self._keyring_provider(),
                    KeyPurpose.USER_SECRETS,
                    _link_ref(user_id),
                    session.session_key.encode(),
                )
                if not await turn.complete(session.username, ciphertext, key_version):
                    await turn.fail(LastFmPendingOutcome.ALREADY_LINKED_ELSEWHERE)
                    return HINT_FAILED
                linked = True
        if linked:
            # Tras cerrar el turno: una pasada que leyera la marca antes del commit del vínculo no vería al
            # usuario y la consumiría sin enviar sus «Me gusta».
            await self._request_love_reconcile()
            return HINT_LINKED
        raise LastFmUnavailableError

    async def _request_love_reconcile(self) -> None:
        """Los «Me gusta» anteriores al vínculo también se envían; un fallo de la marca no deshace el vínculo."""
        if self._gate is None:
            return
        try:
            await self._gate.request_love_reconcile()
        except Exception as error:  # noqa: BLE001 - la marca es secundaria al vínculo
            logger.error("lastfm.love_reconcile_request_failed (%s)", type(error).__name__)

    async def confirm_from_callback(self, token: str | None) -> None:
        """*Callback* público: sin sesión, el dueño sale del hash del token.

        No devuelve nada ni distingue por qué no hizo nada: la página que ve el navegador es siempre la
        misma. Un fallo reintentable de Last.fm deja el pendiente para el botón o el sondeo.
        """
        if token is None or _CALLBACK_TOKEN_SHAPE.fullmatch(token) is None:
            return
        try:
            gateway = self._gateway_or_raise()
        except LastFmNotConfiguredError:
            return
        user_id = await self._store.find_live_pending_user(hashlib.sha256(token.encode()).digest())
        if user_id is None:
            return
        try:
            hint = await self.confirm_pending(user_id, None, gateway)
        except (LastFmNoPendingError, LastFmUnavailableError):
            return
        if hint is not None:
            await self._announce(user_id, hint)

    async def cancel(self, user_id: uuid.UUID) -> None:
        if await self._store.delete_pending(user_id):
            await self._announce(user_id, HINT_UNLINKED)

    async def retry_scrobbles(
        self, user_id: uuid.UUID, *, include_missing_settings: bool
    ) -> LinkStateView:
        """Devuelve a la cola lo no confirmado. Sólo con el vínculo en `linked`."""
        refusal = await self._store.retry_unconfirmed(user_id)
        if refusal is RetryRefusal.NOT_LINKED:
            raise LastFmNotLinkedError
        if refusal is RetryRefusal.AUTH_ERROR:
            raise LastFmAuthErrorError
        if self._on_scrobbles_changed is not None:
            await self._on_scrobbles_changed(user_id)
        return await self.read_state(user_id, include_missing_settings=include_missing_settings)

    async def sync_loved_now(
        self, user_id: uuid.UUID, *, include_missing_settings: bool
    ) -> LinkStateView:
        """«Sync now» de las loved. Devuelve el estado ya recalculado (`syncing`)."""
        result = await self._store.request_loved_sync_now(user_id)
        if result.refusal is SyncNowRefusal.NOT_LINKED:
            raise LastFmNotLinkedError
        if result.refusal is SyncNowRefusal.AUTH_ERROR:
            raise LastFmAuthErrorError
        if result.refusal is SyncNowRefusal.LIMITED:
            raise LovedSyncNowLimitedError(result.retry_after_s)
        await self._announce_loved_sync_changed(user_id)
        return await self.read_state(user_id, include_missing_settings=include_missing_settings)

    async def _announce_loved_sync_changed(self, user_id: uuid.UUID) -> None:
        """El cambio ya está confirmado; que el aviso falle no deshace el 202."""
        if self._on_loved_sync_changed is None:
            return
        try:
            await self._on_loved_sync_changed(user_id)
        except Exception as error:  # noqa: BLE001 - el aviso es best-effort; la relectura lo cubre
            logger.warning("lastfm.loved_sync.notify_failed error=%s", type(error).__name__)

    async def unlink(self, user_id: uuid.UUID, session_id: uuid.UUID | None) -> None:
        if await self._store.unlink(user_id, session_id):
            await self._announce(user_id, HINT_UNLINKED)

    async def _settle_failure(self, turn, error: LastFmError) -> str | None:  # noqa: ANN001
        if error.kind is LastFmErrorKind.NOT_YET_AUTHORIZED:
            is_recent = turn.age_seconds is not None and turn.age_seconds < FAST_POLL_WINDOW_SECONDS
            await turn.postpone(FAST_POLL_INTERVAL_SECONDS if is_recent else POLL_INTERVAL_SECONDS)
            return None
        if error.kind is LastFmErrorKind.TOKEN_INVALID:
            await turn.fail(LastFmPendingOutcome.REJECTED)
            return HINT_FAILED
        if error.kind is LastFmErrorKind.PERMANENT:
            logger.warning("lastfm.link.permanent_error code=%s", error.code)
        # INSTANCE_REJECTED y PERMANENT: `UNAVAILABLE` no llega aquí, lo trata el llamador.
        await turn.fail(LastFmPendingOutcome.PROVIDER_ERROR)
        return HINT_FAILED

    async def _call_lastfm(self, call: Callable[..., T], *args: object) -> T:
        """Llamada síncrona al cliente en un hilo, con plaza limitada y dos plazos separados.

        Esperar plaza tiene su tope (`SLOT_WAIT_SECONDS`) y vencer da `UNAVAILABLE` sin haber llamado
        a Last.fm. Con la plaza, la llamada tiene `CALL_DEADLINE_SECONDS`; vencer también da
        `UNAVAILABLE`. Total <= 10 + 15 = 25 s < 30 s del `idle_in_transaction_session_timeout`.

        El hilo no se puede cancelar, así que la plaza se libera cuando el hilo acaba (callback del
        futuro), no cuando vence el plazo: si no, un Last.fm colgado dejaría más de
        `MAX_CONCURRENT_LASTFM_CALLS` hilos vivos. El cliente corta la lectura por su cuenta.
        """
        # Con parada la auth falla; con disyuntor pasa.
        if self._gate is not None and not (await self._gate.state()).auth_allowed:
            raise LastFmError(LastFmErrorKind.INSTANCE_REJECTED, None, Delivery.NOT_SENT)
        try:
            await asyncio.wait_for(self._lastfm_slots.acquire(), SLOT_WAIT_SECONDS)
        except TimeoutError:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE) from None

        try:
            future = asyncio.get_running_loop().run_in_executor(self._executor, lambda: call(*args))
        except RuntimeError:
            # Tras `shutdown()` el ejecutor rechaza trabajo nuevo: es indisponibilidad, no un fallo 500.
            self._lastfm_slots.release()
            raise LastFmError(LastFmErrorKind.UNAVAILABLE) from None
        except BaseException:
            self._lastfm_slots.release()
            raise

        def release_slot(finished: asyncio.Future[T]) -> None:
            self._lastfm_slots.release()
            # Si ya vencimos nadie espera el resultado: recuperar la excepción evita
            # «Future exception was never retrieved».
            if not finished.cancelled():
                finished.exception()

        future.add_done_callback(release_slot)
        try:
            return await asyncio.wait_for(asyncio.shield(future), CALL_DEADLINE_SECONDS)
        except TimeoutError:
            raise LastFmError(LastFmErrorKind.UNAVAILABLE) from None
        except LastFmError as error:
            await self._record_in_gate(error)
            raise

    async def _record_in_gate(self, error: LastFmError) -> None:
        if self._gate is None:
            return
        try:
            await self._gate.record_auth_failure(error)
        except Exception as gate_error:
            # Un fallo al anotar la puerta no debe tapar el error de Last.fm que lo originó.
            # Sin traceback: puede llevar host y usuario de la base.
            logger.error("lastfm.gate.record_failed code=%s (%s)", error.error_code, type(gate_error).__name__)

    async def _call(self, call: Callable[[], str]) -> str:
        try:
            return await self._call_lastfm(call)
        except LastFmError as error:
            if error.kind is LastFmErrorKind.INSTANCE_REJECTED:
                raise LastFmInstanceRejectedError from None
            raise LastFmUnavailableError from None

    def _gateway_or_raise(self) -> LastFmGateway:
        credentials = self._credentials_loader()
        if credentials is None:
            raise LastFmNotConfiguredError
        return self._gateway_factory(credentials, self._public_url_loader())

    def _decrypt(self, ciphertext: bytes, key_version: int, ref: FieldRef) -> bytes:
        try:
            return decrypt_field(
                self._keyring_provider(), KeyPurpose.USER_SECRETS, ref, ciphertext, key_version
            )
        except FieldDecryptionError as error:
            # Fallo de integridad del servidor: el mensaje lleva tabla/columna/id/versión, nunca bytes.
            logger.error("lastfm.link.decrypt_failed %s", error)
            raise

    async def _announce(self, user_id: uuid.UUID, hint: str) -> None:
        if self._on_changed is not None:
            await self._on_changed(user_id, hint)

    def _view_of(
        self,
        user_id: uuid.UUID,
        snapshot: LinkSnapshot,
        include_missing_settings: bool,
        *,
        pro_required: bool = False,
    ) -> LinkStateView:
        credentials = self._credentials_loader()
        public_url = self._public_url_loader()
        configured = credentials is not None
        missing = (
            _missing_settings(configured, public_url is not None) if include_missing_settings else None
        )
        link, pending = snapshot.link, snapshot.pending
        base = {
            "instance_configured": configured,
            "missing_settings": missing,
            "personalization": personalization_of(
                link is not None, snapshot.readiness, pro_required=pro_required
            ),
            "pro_required": pro_required,
        }
        if link is not None:
            return LinkStateView(
                state=link.status.value, username=link.username, linked_at=link.linked_at,
                pending=None, last_failure=None, scrobbling=snapshot.scrobbling,
                loved_sync=snapshot.loved_sync, **base,
            )
        if not configured:
            return LinkStateView(
                state=STATE_NOT_CONFIGURED, username=None, linked_at=None, pending=None,
                last_failure=None, **base,
            )
        if pending is not None and pending.is_live:
            assert pending.token_ciphertext is not None and pending.token_key_version is not None
            try:
                token = self._decrypt(
                    pending.token_ciphertext, pending.token_key_version, _pending_ref(user_id)
                ).decode()
            except FieldDecryptionError:
                # Ya registrado por `_decrypt`. Un 500 persistente dejaría al usuario sin poder volver a
                # vincular: se degrada a «no vinculado» y `start` sustituye la fila.
                return LinkStateView(
                    state=STATE_NOT_LINKED, username=None, linked_at=None, pending=None,
                    last_failure=LastFmPendingOutcome.PROVIDER_ERROR.value, **base,
                )
            gateway = self._gateway_factory(credentials, public_url)
            view = PendingView(
                authorize_url=gateway.authorize_url(token),
                expires_at=pending.expires_at,
                callback_available=public_url is not None,
            )
            return LinkStateView(
                state=STATE_PENDING, username=None, linked_at=None, pending=view,
                last_failure=None, **base,
            )
        return LinkStateView(
            state=STATE_NOT_LINKED, username=None, linked_at=None, pending=None,
            last_failure=_last_failure(pending), **base,
        )


def _last_failure(pending) -> str | None:  # noqa: ANN001
    if pending is None:
        return None
    if pending.outcome is not None:
        return pending.outcome.value
    # Caducado que el worker aún no ha cerrado.
    return LastFmPendingOutcome.EXPIRED.value


def _missing_settings(credentials_present: bool, public_url_present: bool) -> tuple[str, ...]:
    missing: list[str] = []
    if not credentials_present:
        missing += [LASTFM_API_KEY_ENV, LASTFM_SHARED_SECRET_ENV]
    if not public_url_present:
        missing.append(PUBLIC_URL_ENV)
    return tuple(missing)


def _pending_ref(user_id: uuid.UUID) -> FieldRef:
    return FieldRef(_PENDING_TABLE, "token_ciphertext", str(user_id))


def _link_ref(user_id: uuid.UUID) -> FieldRef:
    return FieldRef(_LINK_TABLE, "session_key_ciphertext", str(user_id))
