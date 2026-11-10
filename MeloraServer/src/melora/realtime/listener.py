"""Escucha de `melora_downloads` y `melora_progress` (M19 S6a, spec §1.4).

Una conexión asyncpg **dedicada, fuera del pool de SQLAlchemy, que nunca abre
una transacción**: sólo `LISTEN`. Una transacción abierta en una conexión que
escucha retiene la cola de avisos de PostgreSQL y la llena.

`NOTIFY` no está autenticado: cualquiera con `CONNECT` puede publicar en estos
canales. Por eso el listener sólo entrega (a) la señal «algo cambió», sin
usuario, y (b) valores de progreso que han pasado un parseo estricto. Nada de
lo que llega aquí decide autorización ni visibilidad; quien lo reciba debe
releer de la base antes de decidir nada.

Los avisos inválidos se descartan con un registro limitado (una línea por
canal y minuto) que **no repite el payload ni su texto**: lo escribe cualquiera.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import asyncpg

from melora.acquisition.models import JobPhase
from melora.identity.account_events_notify import (
    ACCOUNT_EVENTS_CHANNEL,
    EVENT_PERMISSIONS_CHANGED,
    EVENT_SESSION_REVOKED,
    EVENT_STATUS_CHANGED,
    SESSION_REVOKED_REASON_CODES,
)
from melora.media.artwork_interest import ArtworkInterest
from melora.media.artwork_notify import ARTWORK_CHANNEL
from melora.media.artwork_refs import ArtworkRef
from melora.media.artwork_states import WireArtworkState
from melora.lastfm.link_notify import ACCOUNT_LINKS_CHANNEL, LINK_EVENT_STATES
from melora.lastfm.personalization_notify import (
    INVALIDATION_SCOPES,
    PERSONALIZATION_CHANNEL,
    PERSONALIZATION_MIXES_CHANNEL,
    SCOPE_ALL,
)
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL
from melora.lastfm.scrobbling_notify import SCROBBLING_CHANNEL
from melora.library.playlist_import_notify import IMPORTS_CHANNEL
from melora.platform.config import Settings

logger = logging.getLogger(__name__)

# Ventana de agrupación de avisos de carátulas (spec m27 §1.10).
ARTWORK_BATCH_SECONDS = 0.25
# Cota de ids pendientes entre dos relecturas; el resto se descarta y lo
# recupera el cliente por la renovación (R-M4).
MAX_PENDING_ARTWORK_IDS = 5000
# Ventana de agrupación de avisos de importaciones (spec m20 §1.9: como mucho un evento cada
# 2 s por importación) y cota de pares pendientes entre dos relecturas.
IMPORT_BATCH_SECONDS = 2.0
MAX_PENDING_IMPORTS = 1000
MAX_IMPORT_PAYLOAD_BYTES = 200
_CANONICAL_UUID_LENGTH = 36
# Avisos de vinculación de cuenta (M21 S8): una ráfaga de un mismo usuario se funde en el último.
ACCOUNT_LINK_BATCH_SECONDS = 0.5
MAX_PENDING_ACCOUNT_LINKS = 1000
MAX_ACCOUNT_LINK_PAYLOAD_BYTES = 120
# Avisos de cambios en el scrobbling (M22 S13): una ráfaga de un mismo usuario se funde en un evento.
SCROBBLING_BATCH_SECONDS = 0.5
MAX_PENDING_SCROBBLING_USERS = 1000
MAX_SCROBBLING_PAYLOAD_BYTES = 80
# Avisos de la sincronización de loved (M22b S7-5): una ráfaga de un mismo usuario se funde en un evento.
LOVED_SYNC_BATCH_SECONDS = 0.5
MAX_PENDING_LOVED_SYNC_USERS = 1000
MAX_LOVED_SYNC_PAYLOAD_BYTES = 80
# Avisos de estado de personalización (M23a S13): el último par de un usuario gana en una ráfaga.
PERSONALIZATION_BATCH_SECONDS = 0.5
MAX_PENDING_PERSONALIZATION = 1000
MAX_PERSONALIZATION_PAYLOAD_BYTES = 200
MAX_PERSONALIZATION_FIELD_LENGTH = 64
# Avisos de mixes invalidados (M23b S11b): una ráfaga de un usuario se funde y `all` gana a `mixes`.
MIX_INVALIDATION_BATCH_SECONDS = 0.5
MAX_PENDING_MIX_INVALIDATIONS = 1000
MAX_MIX_INVALIDATION_PAYLOAD_BYTES = 100

DOWNLOADS_CHANNEL = "melora_downloads"
PROGRESS_CHANNEL = "melora_progress"
# Aviso sin carga del planificador de descargas (migracion 0066, spec m24c 1.2).
SCHEDULER_CHANNEL = "melora_scheduler"

MAX_PROGRESS_PAYLOAD_BYTES = 300
# `attempt_no` es int4 en la base, y `seq` es un contador por intento que nunca
# se acerca; la misma cota sirve para los dos.
MAX_ATTEMPT_OR_SEQ = 2**31 - 1
# 1 PiB: muy por encima de cualquier fichero de audio, muy por debajo de lo
# que desbordaría un entero de 64 bits o de JavaScript.
MAX_BYTES = 2**50

RECONNECT_INITIAL_DELAY_SECONDS = 1.0
RECONNECT_MAX_DELAY_SECONDS = 30.0
# Una conexión que muere sin EOF ni RST (cable, NAT, firewall) no avisa a
# `add_termination_listener`: sólo un ping la delata.
PING_INTERVAL_SECONDS = 20.0
PING_TIMEOUT_SECONDS = 5.0
CLOSE_TIMEOUT_SECONDS = 5.0
_INVALID_LOG_INTERVAL_SECONDS = 60.0

_PROGRESS_KEYS = frozenset({"j", "a", "s", "b", "t", "p", "v"})
_IMPORT_KEYS = frozenset({"user_id", "import_id"})
_ACCOUNT_LINK_KEYS = frozenset({"user_id", "state"})
_USER_ID_ONLY_KEYS = frozenset({"user_id"})
_PERSONALIZATION_KEYS = frozenset({"user_id", "state", "reason_code"})
_MIX_INVALIDATION_KEYS = frozenset({"user_id", "scope"})


@dataclass(frozen=True)
class ProgressNotice:
    job_id: uuid.UUID
    attempt_no: int
    seq: int
    bytes_done: int
    bytes_total: int | None
    phase: JobPhase
    speed_bps: int | None = None


@dataclass(frozen=True)
class ArtworkChange:
    """Costura hacia S11b: una carátula releída de la base y con el alias resuelto.

    `requested_id` es el id avisado (el que un cliente pudo anotar); `artwork_id`
    es el de la superviviente, que es el que se firma y se sirve.
    """

    requested_id: uuid.UUID
    artwork_id: uuid.UUID
    state: WireArtworkState
    blurhash: str | None


@dataclass(frozen=True)
class ImportChange:
    """Una importación releída de la base, ya con su dueño comprobado."""

    user_id: uuid.UUID
    import_id: uuid.UUID
    playlist_id: uuid.UUID | None
    state: str


@dataclass(frozen=True)
class LovedSyncChange:
    """El estado de la sincronización de loved de un usuario con vínculo, releído de la base."""

    user_id: uuid.UUID
    state: str


@dataclass(frozen=True)
class AccountLinkChange:
    """Un usuario cuya vinculación de cuenta cambió, ya comprobado que existe.

    `state` es sólo la pista del aviso; no lleva datos de la cuenta externa.
    """

    user_id: uuid.UUID
    state: str


@dataclass(frozen=True)
class AccountEvent:
    """Un cambio de cuenta (ADR-0039 §7). El aviso no está autenticado: sólo sirve para enrutar
    a los streams de `user_id` y cerrarlos; el cliente relee el estado real de la base."""

    user_id: uuid.UUID
    type: str
    permissions_version: int | None = None
    session_id: uuid.UUID | None = None
    reason_code: str | None = None


_ACCOUNT_EVENT_KEYS = {
    EVENT_PERMISSIONS_CHANGED: frozenset({"user_id", "type", "permissions_version"}),
    EVENT_STATUS_CHANGED: frozenset({"user_id", "type", "status"}),
    EVENT_SESSION_REVOKED: frozenset({"user_id", "type", "session_id", "reason_code"}),
}
MAX_ACCOUNT_EVENT_PAYLOAD_BYTES = 400
_MAX_PERMISSIONS_VERSION = 2**63 - 1
_STATUS_DISABLED = "disabled"


def parse_account_event_payload(payload: object) -> AccountEvent | None:
    """El evento de un aviso de `melora_account_events`, o `None` si no es exactamente el que emite S5."""
    if type(payload) is not str or len(payload) > MAX_ACCOUNT_EVENT_PAYLOAD_BYTES:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict:
        return None
    event_type = decoded.get("type")
    if type(event_type) is not str or decoded.keys() != _ACCOUNT_EVENT_KEYS.get(event_type):
        return None
    user_id = _canonical_uuid(decoded["user_id"])
    if user_id is None:
        return None
    if event_type == EVENT_PERMISSIONS_CHANGED:
        version = decoded["permissions_version"]
        if not _is_int_in(version, 0, _MAX_PERMISSIONS_VERSION):
            return None
        return AccountEvent(user_id, event_type, permissions_version=version)
    if event_type == EVENT_STATUS_CHANGED:
        if decoded["status"] != _STATUS_DISABLED:
            return None
        return AccountEvent(user_id, event_type)
    session_id = _canonical_uuid(decoded["session_id"])
    reason_code = decoded["reason_code"]
    if (
        session_id is None
        or type(reason_code) is not str
        or reason_code not in SESSION_REVOKED_REASON_CODES
    ):
        return None
    return AccountEvent(user_id, event_type, session_id=session_id, reason_code=reason_code)


def parse_account_link_payload(payload: object) -> tuple[uuid.UUID, str] | None:
    """`(user_id, state)` de un aviso de `melora_account_links`, o `None`.

    No se confía en él: sólo decide a qué usuario avisar, y la relectura exige que exista.
    """
    if type(payload) is not str or len(payload) > MAX_ACCOUNT_LINK_PAYLOAD_BYTES:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _ACCOUNT_LINK_KEYS:
        return None
    user_id = _canonical_uuid(decoded["user_id"])
    state = decoded["state"]
    if user_id is None or type(state) is not str or state not in LINK_EVENT_STATES:
        return None
    return user_id, state


@dataclass(frozen=True)
class PersonalizationChange:
    """El estado publicado de personalización de un usuario, releído de la base."""

    user_id: uuid.UUID
    state: str
    reason_code: str


def parse_personalization_payload(payload: object) -> tuple[uuid.UUID, str, str] | None:
    """`(user_id, state, reason_code)` de un aviso de `melora_personalization`, o `None`.

    No se confía en él: sólo decide a qué usuario releer; lo que se entrega sale de la relectura.
    """
    if type(payload) is not str or len(payload) > MAX_PERSONALIZATION_PAYLOAD_BYTES:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _PERSONALIZATION_KEYS:
        return None
    user_id = _canonical_uuid(decoded["user_id"])
    state = decoded["state"]
    reason_code = decoded["reason_code"]
    for text_field in (state, reason_code):
        if type(text_field) is not str or not 0 < len(text_field) <= MAX_PERSONALIZATION_FIELD_LENGTH:
            return None
    if user_id is None:
        return None
    return user_id, state, reason_code


@dataclass(frozen=True)
class MixInvalidation:
    """Los mixes de un usuario cambiaron. `mix_ids` sale de la base, no del aviso; vacío con `all`."""

    user_id: uuid.UUID
    scope: str
    mix_ids: tuple[uuid.UUID, ...] = ()


def parse_mix_invalidation_payload(payload: object) -> tuple[uuid.UUID, str] | None:
    """`(user_id, scope)` de un aviso de `melora_personalization_mixes`, o `None`.

    No se confía en él: sólo decide a qué usuario releer los ids de sus mixes.
    """
    if type(payload) is not str or len(payload) > MAX_MIX_INVALIDATION_PAYLOAD_BYTES:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _MIX_INVALIDATION_KEYS:
        return None
    user_id = _canonical_uuid(decoded["user_id"])
    scope = decoded["scope"]
    if user_id is None or type(scope) is not str or scope not in INVALIDATION_SCOPES:
        return None
    return user_id, scope


def parse_scrobbling_payload(payload: object) -> uuid.UUID | None:
    """El `user_id` de un aviso de `melora_lastfm_scrobbling`, o `None`.

    No se confía en él: sólo decide a qué usuario avisar, y la relectura exige que exista.
    """
    return _parse_user_id_payload(payload, MAX_SCROBBLING_PAYLOAD_BYTES)


def parse_loved_sync_payload(payload: object) -> uuid.UUID | None:
    """El `user_id` de un aviso de `melora_loved_sync`, o `None` (A26).

    `NOTIFY` no está autenticado: el `user_id` sólo decide a qué usuario releer; el `state` nunca
    viaja en el aviso. Una sola clave, UUID canónico; cualquier otra cosa se descarta.
    """
    return _parse_user_id_payload(payload, MAX_LOVED_SYNC_PAYLOAD_BYTES)


def _parse_user_id_payload(payload: object, max_bytes: int) -> uuid.UUID | None:
    """Un aviso `{"user_id": <uuid canónico>}` sin más claves, o `None`."""
    if type(payload) is not str or len(payload) > max_bytes:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _USER_ID_ONLY_KEYS:
        return None
    return _canonical_uuid(decoded["user_id"])


def _canonical_uuid(value: object) -> uuid.UUID | None:
    if type(value) is not str or len(value) != _CANONICAL_UUID_LENGTH:
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value else None


def parse_import_payload(payload: object) -> tuple[uuid.UUID, uuid.UUID] | None:
    """`(user_id, import_id)` de un aviso de `melora_imports`, o `None`.

    No se confía en él: sólo decide qué importaciones releer, y la relectura exige que el
    par coincida en la base.
    """
    if type(payload) is not str or len(payload) > MAX_IMPORT_PAYLOAD_BYTES:
        return None
    try:
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _IMPORT_KEYS:
        return None
    user_id = _canonical_uuid(decoded["user_id"])
    import_id = _canonical_uuid(decoded["import_id"])
    if user_id is None or import_id is None:
        return None
    return user_id, import_id


def parse_artwork_payload(payload: object) -> uuid.UUID | None:
    """El aviso de carátulas es sólo un UUID canónico; cualquier otra cosa se descarta.

    No se confía en él: sólo decide qué filas releer.
    """
    if type(payload) is not str or len(payload) != _CANONICAL_UUID_LENGTH:
        return None
    try:
        artwork_id = uuid.UUID(payload)
    except ValueError:
        return None
    return artwork_id if str(artwork_id) == payload else None


def is_valid_downloads_payload(payload: object) -> bool:
    """`melora_downloads` sólo admite el payload vacío (ADR-0027, enmienda)."""
    return type(payload) is str and payload == ""


def is_valid_scheduler_payload(payload: object) -> bool:
    """`melora_scheduler` sólo admite el payload vacío, como `melora_downloads`."""
    return type(payload) is str and payload == ""


def _is_int_in(value: object, minimum: int, maximum: int) -> bool:
    # `type(...) is int` y no `isinstance`: `True` es un `int` en Python.
    return type(value) is int and minimum <= value <= maximum


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("clave duplicada")
    return dict(pairs)


def _reject_constant(_name: str) -> Any:
    raise ValueError("constante no permitida")


def parse_progress_payload(payload: object) -> ProgressNotice | None:
    """Devuelve el aviso validado, o `None` si el payload no es exactamente el
    que construye `build_progress_payload`."""
    if type(payload) is not str or len(payload) > MAX_PROGRESS_PAYLOAD_BYTES:
        return None
    try:
        if len(payload.encode("utf-8")) > MAX_PROGRESS_PAYLOAD_BYTES:
            return None
        decoded = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if type(decoded) is not dict or decoded.keys() != _PROGRESS_KEYS:
        return None

    job_text = decoded["j"]
    if type(job_text) is not str:
        return None
    try:
        job_id = uuid.UUID(job_text)
    except ValueError:
        return None
    # `UUID()` acepta llaves, `urn:` y sin guiones; el worker sólo emite la
    # forma canónica, y aceptar otras sólo ensancha lo que un NOTIFY falso
    # puede probar.
    if str(job_id) != job_text:
        return None

    attempt_no, seq = decoded["a"], decoded["s"]
    bytes_done, bytes_total = decoded["b"], decoded["t"]
    if not _is_int_in(attempt_no, 1, MAX_ATTEMPT_OR_SEQ):
        return None
    if not _is_int_in(seq, 1, MAX_ATTEMPT_OR_SEQ):
        return None
    if not _is_int_in(bytes_done, 0, MAX_BYTES):
        return None
    if bytes_total is not None and not _is_int_in(bytes_total, 0, MAX_BYTES):
        return None
    speed_bps = decoded["v"]
    if speed_bps is not None and not _is_int_in(speed_bps, 0, MAX_BYTES):
        return None

    phase_text = decoded["p"]
    if type(phase_text) is not str:
        return None
    try:
        phase = JobPhase(phase_text)
    except ValueError:
        return None

    return ProgressNotice(
        job_id=job_id,
        attempt_no=attempt_no,
        seq=seq,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        phase=phase,
        speed_bps=speed_bps,
    )


async def connect_with_app_role(settings: Settings) -> asyncpg.Connection:
    """Conexión dedicada del rol `melora_app`, construida por componentes (una
    contraseña con `@` o `%` no puede desviar el destino ni cambiar de valor)."""
    credentials = settings.db_app
    if credentials.password is None:
        raise RuntimeError("falta la contraseña del rol de la API para escuchar")
    return await asyncpg.connect(
        user=credentials.user,
        password=credentials.password,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )


class RealtimeListener:
    """Mantiene la escucha y entrega lo validado a tres callbacks síncronos.

    - `on_downloads_changed()`: llegó un aviso vacío de `melora_downloads`.
    - `on_progress(notice)`: llegó un aviso de progreso válido.
    - `on_reconnect()`: se restableció la escucha tras perderla; se pudieron
      perder avisos, así que quien lo reciba debe marcarlo todo como sucio.
    - `on_listening()` (opcional): termina la suscripción de los canales, en la
      primera conexión y en cada reconexión. Antes del primer LISTEN también se
      pierden avisos, pero ahí `on_reconnect` no se llama.

    Los callbacks se llaman desde el bucle de eventos y no deben bloquear; una
    excepción suya se registra (sólo su tipo) y no detiene la escucha.
    """

    def __init__(
        self,
        *,
        connect: Callable[[], Awaitable[Any]],
        on_downloads_changed: Callable[[], None],
        on_progress: Callable[[ProgressNotice], None],
        on_reconnect: Callable[[], None],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        ping_interval_seconds: float = PING_INTERVAL_SECONDS,
        ping_timeout_seconds: float = PING_TIMEOUT_SECONDS,
        read_artwork: Callable[[list[uuid.UUID]], Awaitable[dict[uuid.UUID, ArtworkRef]]]
        | None = None,
        on_artwork_changes: Callable[[list[ArtworkChange]], None] | None = None,
        artwork_batch_seconds: float = ARTWORK_BATCH_SECONDS,
        artwork_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_artwork_aliases: Callable[[list[uuid.UUID], int], Awaitable[list[uuid.UUID]]]
        | None = None,
        artwork_interest: ArtworkInterest | None = None,
        read_imports: Callable[
            [list[tuple[uuid.UUID, uuid.UUID]]], Awaitable[list[ImportChange]]
        ]
        | None = None,
        on_import_changes: Callable[[list[ImportChange]], None] | None = None,
        import_batch_seconds: float = IMPORT_BATCH_SECONDS,
        import_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_account_links: Callable[
            [list[tuple[uuid.UUID, str]]], Awaitable[list[AccountLinkChange]]
        ]
        | None = None,
        on_account_link_changes: Callable[[list[AccountLinkChange]], None] | None = None,
        account_link_batch_seconds: float = ACCOUNT_LINK_BATCH_SECONDS,
        account_link_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_personalization: Callable[
            [list[uuid.UUID]], Awaitable[list[PersonalizationChange]]
        ]
        | None = None,
        on_personalization_changes: Callable[[list[PersonalizationChange]], None] | None = None,
        personalization_batch_seconds: float = PERSONALIZATION_BATCH_SECONDS,
        personalization_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_mix_invalidations: Callable[
            [list[tuple[uuid.UUID, str]]], Awaitable[list[MixInvalidation]]
        ]
        | None = None,
        on_mix_invalidations: Callable[[list[MixInvalidation]], None] | None = None,
        mix_invalidation_batch_seconds: float = MIX_INVALIDATION_BATCH_SECONDS,
        mix_invalidation_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_existing_users: Callable[[list[uuid.UUID]], Awaitable[list[uuid.UUID]]] | None = None,
        on_scrobbling_changes: Callable[[list[uuid.UUID]], None] | None = None,
        scrobbling_batch_seconds: float = SCROBBLING_BATCH_SECONDS,
        scrobbling_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_loved_sync: Callable[[list[uuid.UUID]], Awaitable[list[LovedSyncChange]]] | None = None,
        on_loved_sync_changes: Callable[[list[LovedSyncChange]], None] | None = None,
        loved_sync_batch_seconds: float = LOVED_SYNC_BATCH_SECONDS,
        loved_sync_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_account_event: Callable[[AccountEvent], None] | None = None,
        on_scheduler_changed: Callable[[], None] | None = None,
        on_listening: Callable[[], None] | None = None,
    ) -> None:
        """`read_artwork_aliases` y `artwork_interest` van juntos: sin los dos no se expande."""
        self._read_artwork = read_artwork
        self._read_artwork_aliases = read_artwork_aliases
        self._artwork_interest = artwork_interest
        self._on_artwork_changes = on_artwork_changes
        self._artwork_batch_seconds = artwork_batch_seconds
        self._artwork_sleep = artwork_sleep
        self._pending_artwork_ids: dict[uuid.UUID, None] = {}
        self._read_imports = read_imports
        self._on_import_changes = on_import_changes
        self._import_batch_seconds = import_batch_seconds
        self._import_sleep = import_sleep
        self._pending_imports: dict[tuple[uuid.UUID, uuid.UUID], None] = {}
        self._import_wakeup = asyncio.Event()
        self._read_account_links = read_account_links
        self._on_account_link_changes = on_account_link_changes
        self._account_link_batch_seconds = account_link_batch_seconds
        self._account_link_sleep = account_link_sleep
        self._pending_account_links: dict[uuid.UUID, str] = {}
        self._account_link_wakeup = asyncio.Event()
        self._read_personalization = read_personalization
        self._on_personalization_changes = on_personalization_changes
        self._personalization_batch_seconds = personalization_batch_seconds
        self._personalization_sleep = personalization_sleep
        self._pending_personalization: dict[uuid.UUID, None] = {}
        self._personalization_wakeup = asyncio.Event()
        self._read_mix_invalidations = read_mix_invalidations
        self._on_mix_invalidations = on_mix_invalidations
        self._mix_invalidation_batch_seconds = mix_invalidation_batch_seconds
        self._mix_invalidation_sleep = mix_invalidation_sleep
        self._pending_mix_invalidations: dict[uuid.UUID, str] = {}
        self._mix_invalidation_wakeup = asyncio.Event()
        self._read_existing_users = read_existing_users
        self._on_scrobbling_changes = on_scrobbling_changes
        self._scrobbling_batch_seconds = scrobbling_batch_seconds
        self._scrobbling_sleep = scrobbling_sleep
        self._pending_scrobbling_users: dict[uuid.UUID, None] = {}
        self._scrobbling_wakeup = asyncio.Event()
        self._read_loved_sync = read_loved_sync
        self._on_loved_sync_changes = on_loved_sync_changes
        self._loved_sync_batch_seconds = loved_sync_batch_seconds
        self._loved_sync_sleep = loved_sync_sleep
        self._pending_loved_sync_users: dict[uuid.UUID, None] = {}
        self._loved_sync_wakeup = asyncio.Event()
        self._on_account_event = on_account_event
        self._on_scheduler_changed = on_scheduler_changed
        self._artwork_wakeup = asyncio.Event()
        self._ping_interval_seconds = ping_interval_seconds
        self._ping_timeout_seconds = ping_timeout_seconds
        self._connect = connect
        self._on_downloads_changed = on_downloads_changed
        self._on_progress = on_progress
        self._on_reconnect = on_reconnect
        self._on_listening = on_listening
        self._sleep = sleep
        self._monotonic = monotonic
        self._connection_lost = asyncio.Event()
        self._last_invalid_logged_at: dict[str, float] = {}

    def set_artwork_sink(self, on_artwork_changes: Callable[[list[ArtworkChange]], None]) -> None:
        """Donde S11b recibe las carátulas releídas. Sin destino no se relee nada."""
        self._on_artwork_changes = on_artwork_changes

    def set_import_sink(self, on_import_changes: Callable[[list[ImportChange]], None]) -> None:
        """Donde el hub recibe las importaciones releídas. Sin destino no se relee nada."""
        self._on_import_changes = on_import_changes

    def set_account_link_sink(
        self, on_account_link_changes: Callable[[list[AccountLinkChange]], None]
    ) -> None:
        """Donde el hub recibe los cambios de vinculación releídos."""
        self._on_account_link_changes = on_account_link_changes

    def set_personalization_sink(
        self, on_personalization_changes: Callable[[list[PersonalizationChange]], None]
    ) -> None:
        """Donde el hub recibe los estados de personalización releídos."""
        self._on_personalization_changes = on_personalization_changes

    def set_mix_invalidation_sink(
        self, on_mix_invalidations: Callable[[list[MixInvalidation]], None]
    ) -> None:
        """Donde el hub recibe los mixes invalidados ya releídos."""
        self._on_mix_invalidations = on_mix_invalidations

    def set_scrobbling_sink(self, on_scrobbling_changes: Callable[[list[uuid.UUID]], None]) -> None:
        """Donde el hub recibe los usuarios cuyo scrobbling cambió."""
        self._on_scrobbling_changes = on_scrobbling_changes

    def set_loved_sync_sink(
        self, on_loved_sync_changes: Callable[[list[LovedSyncChange]], None]
    ) -> None:
        """Donde el hub recibe los estados de loved ya releídos."""
        self._on_loved_sync_changes = on_loved_sync_changes

    def set_account_event_sink(self, on_account_event: Callable[[AccountEvent], None]) -> None:
        """Donde el hub y el registro de streams reciben los cambios de cuenta ya validados."""
        self._on_account_event = on_account_event

    def set_scheduler_sink(self, on_scheduler_changed: Callable[[], None]) -> None:
        """Donde la API recibe el aviso del planificador (pausa, paralelismo, freno)."""
        self._on_scheduler_changed = on_scheduler_changed

    def _on_scheduler_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        sink = self._on_scheduler_changed
        if not is_valid_scheduler_payload(payload):
            self._log_invalid(SCHEDULER_CHANNEL)
            return
        if sink is not None:
            self._call(sink, "on_scheduler_changed")

    def _on_account_event_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        event = parse_account_event_payload(payload)
        sink = self._on_account_event
        if event is None:
            self._log_invalid(ACCOUNT_EVENTS_CHANNEL)
            return
        if sink is not None:
            # Sin lote ni relectura: cerrar un stream no puede esperar, y no se decide nada con el aviso.
            self._call(lambda: sink(event), "on_account_event")

    async def run(self) -> None:
        """Escucha hasta que se cancele la tarea."""
        flushers = []
        if self._read_existing_users is not None:
            flushers.append(
                asyncio.create_task(self._flush_scrobbling_loop(), name="scrobbling-flusher")
            )
        if self._read_artwork is not None:
            flushers.append(
                asyncio.create_task(self._flush_artwork_loop(), name="artwork-flusher")
            )
        if self._read_imports is not None:
            flushers.append(asyncio.create_task(self._flush_import_loop(), name="import-flusher"))
        if self._read_account_links is not None:
            flushers.append(
                asyncio.create_task(self._flush_account_link_loop(), name="account-link-flusher")
            )
        if self._read_personalization is not None:
            flushers.append(
                asyncio.create_task(
                    self._flush_personalization_loop(), name="personalization-flusher"
                )
            )
        if self._read_mix_invalidations is not None:
            flushers.append(
                asyncio.create_task(
                    self._flush_mix_invalidation_loop(), name="mix-invalidation-flusher"
                )
            )
        if self._read_loved_sync is not None:
            flushers.append(
                asyncio.create_task(self._flush_loved_sync_loop(), name="loved-sync-flusher")
            )
        try:
            await self._run_connection_loop()
        finally:
            for flusher in flushers:
                flusher.cancel()
            await asyncio.gather(*flushers, return_exceptions=True)

    async def _flush_scrobbling_loop(self) -> None:
        while True:
            await self._scrobbling_wakeup.wait()
            self._scrobbling_wakeup.clear()
            await self._scrobbling_sleep(self._scrobbling_batch_seconds)
            await self._flush_scrobbling_batch()

    async def _flush_scrobbling_batch(self) -> None:
        batch = list(self._pending_scrobbling_users)
        self._pending_scrobbling_users.clear()
        sink = self._on_scrobbling_changes
        if not batch or sink is None or self._read_existing_users is None:
            return
        try:
            users = await self._read_existing_users(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee al reconectar (`hello`).
            logger.warning("No se pudo releer un lote de scrobbling (%s)", type(exc).__name__)
            return
        if users:
            self._call(lambda: sink(users), "on_scrobbling_changes")

    def _on_scrobbling_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        user_id = parse_scrobbling_payload(payload)
        if user_id is None or (
            len(self._pending_scrobbling_users) >= MAX_PENDING_SCROBBLING_USERS
            and user_id not in self._pending_scrobbling_users
        ):
            self._log_invalid(SCROBBLING_CHANNEL)
            return
        self._pending_scrobbling_users[user_id] = None
        self._scrobbling_wakeup.set()

    async def _flush_loved_sync_loop(self) -> None:
        while True:
            await self._loved_sync_wakeup.wait()
            self._loved_sync_wakeup.clear()
            await self._loved_sync_sleep(self._loved_sync_batch_seconds)
            await self._flush_loved_sync_batch()

    async def _flush_loved_sync_batch(self) -> None:
        batch = list(self._pending_loved_sync_users)
        self._pending_loved_sync_users.clear()
        sink = self._on_loved_sync_changes
        if not batch or sink is None or self._read_loved_sync is None:
            return
        try:
            changes = await self._read_loved_sync(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee al reconectar (`hello`).
            logger.warning("No se pudo releer un lote de loved sync (%s)", type(exc).__name__)
            return
        if changes:
            self._call(lambda: sink(changes), "on_loved_sync_changes")

    def _on_loved_sync_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        user_id = parse_loved_sync_payload(payload)
        if user_id is None or (
            len(self._pending_loved_sync_users) >= MAX_PENDING_LOVED_SYNC_USERS
            and user_id not in self._pending_loved_sync_users
        ):
            self._log_invalid(LOVED_SYNC_CHANNEL)
            return
        self._pending_loved_sync_users[user_id] = None
        self._loved_sync_wakeup.set()

    async def _flush_account_link_loop(self) -> None:
        while True:
            await self._account_link_wakeup.wait()
            self._account_link_wakeup.clear()
            await self._account_link_sleep(self._account_link_batch_seconds)
            await self._flush_account_link_batch()

    async def _flush_account_link_batch(self) -> None:
        batch = list(self._pending_account_links.items())
        self._pending_account_links.clear()
        sink = self._on_account_link_changes
        if not batch or sink is None or self._read_account_links is None:
            return
        try:
            changes = await self._read_account_links(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee al reconectar (`hello`).
            logger.warning("No se pudo releer un lote de vinculaciones (%s)", type(exc).__name__)
            return
        if changes:
            self._call(lambda: sink(changes), "on_account_link_changes")

    def _on_account_link_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        notice = parse_account_link_payload(payload)
        if notice is None or (
            len(self._pending_account_links) >= MAX_PENDING_ACCOUNT_LINKS
            and notice[0] not in self._pending_account_links
        ):
            self._log_invalid(ACCOUNT_LINKS_CHANNEL)
            return
        # El último estado del usuario gana: una ráfaga se entrega como un solo evento.
        self._pending_account_links[notice[0]] = notice[1]
        self._account_link_wakeup.set()

    async def _flush_personalization_loop(self) -> None:
        while True:
            await self._personalization_wakeup.wait()
            self._personalization_wakeup.clear()
            await self._personalization_sleep(self._personalization_batch_seconds)
            await self._flush_personalization_batch()

    async def _flush_personalization_batch(self) -> None:
        batch = list(self._pending_personalization)
        self._pending_personalization.clear()
        sink = self._on_personalization_changes
        if not batch or sink is None or self._read_personalization is None:
            return
        try:
            changes = await self._read_personalization(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee `GET .../lastfm` al reconectar.
            logger.warning("No se pudo releer un lote de personalización (%s)", type(exc).__name__)
            return
        if changes:
            self._call(lambda: sink(changes), "on_personalization_changes")

    def _on_personalization_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        notice = parse_personalization_payload(payload)
        if notice is None or (
            len(self._pending_personalization) >= MAX_PENDING_PERSONALIZATION
            and notice[0] not in self._pending_personalization
        ):
            self._log_invalid(PERSONALIZATION_CHANNEL)
            return
        self._pending_personalization[notice[0]] = None
        self._personalization_wakeup.set()

    async def _flush_mix_invalidation_loop(self) -> None:
        while True:
            await self._mix_invalidation_wakeup.wait()
            self._mix_invalidation_wakeup.clear()
            await self._mix_invalidation_sleep(self._mix_invalidation_batch_seconds)
            await self._flush_mix_invalidation_batch()

    async def _flush_mix_invalidation_batch(self) -> None:
        batch = list(self._pending_mix_invalidations.items())
        self._pending_mix_invalidations.clear()
        sink = self._on_mix_invalidations
        if not batch or sink is None or self._read_mix_invalidations is None:
            return
        try:
            changes = await self._read_mix_invalidations(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee los mixes al reconectar (`scope: all`).
            logger.warning("No se pudo releer un lote de mixes (%s)", type(exc).__name__)
            return
        if changes:
            self._call(lambda: sink(changes), "on_mix_invalidations")

    def _on_mix_invalidation_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        notice = parse_mix_invalidation_payload(payload)
        if notice is None or (
            len(self._pending_mix_invalidations) >= MAX_PENDING_MIX_INVALIDATIONS
            and notice[0] not in self._pending_mix_invalidations
        ):
            self._log_invalid(PERSONALIZATION_MIXES_CHANNEL)
            return
        user_id, scope = notice
        # `all` gana a `mixes` dentro de la misma ventana: el cliente lo relee todo de todas formas.
        if self._pending_mix_invalidations.get(user_id) != SCOPE_ALL:
            self._pending_mix_invalidations[user_id] = scope
        self._mix_invalidation_wakeup.set()

    async def _flush_import_loop(self) -> None:
        while True:
            await self._import_wakeup.wait()
            self._import_wakeup.clear()
            # Como con las carátulas: la ventana se espera antes de tomar el lote.
            await self._import_sleep(self._import_batch_seconds)
            await self._flush_import_batch()

    async def _flush_import_batch(self) -> None:
        batch = list(self._pending_imports)
        self._pending_imports.clear()
        sink = self._on_import_changes
        if not batch or sink is None or self._read_imports is None:
            return
        try:
            changes = await self._read_imports(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: el cliente relee al reconectar (`hello`).
            logger.warning("No se pudo releer un lote de importaciones (%s)", type(exc).__name__)
            return
        if changes:
            self._call(lambda: sink(changes), "on_import_changes")

    def _on_import_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        pair = parse_import_payload(payload)
        if pair is None or (
            len(self._pending_imports) >= MAX_PENDING_IMPORTS and pair not in self._pending_imports
        ):
            self._log_invalid(IMPORTS_CHANNEL)
            return
        self._pending_imports[pair] = None
        self._import_wakeup.set()

    async def _flush_artwork_loop(self) -> None:
        while True:
            await self._artwork_wakeup.wait()
            self._artwork_wakeup.clear()
            # La ventana se espera antes de tomar el lote: los avisos que lleguen
            # durante ella entran en la misma relectura.
            await self._artwork_sleep(self._artwork_batch_seconds)
            await self._flush_artwork_batch()

    async def _flush_artwork_batch(self) -> None:
        batch = list(self._pending_artwork_ids)
        self._pending_artwork_ids.clear()
        sink = self._on_artwork_changes
        if not batch or sink is None or self._read_artwork is None:
            return
        batch = batch + await self._interested_aliases(batch)
        try:
            refs = await self._read_artwork(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Se descarta el lote: reencolarlo haría un bucle caliente con la base
            # caída, y el cliente se recupera al reabrir el stream (R-M4).
            logger.warning("No se pudo releer un lote de carátulas (%s)", type(exc).__name__)
            return
        changes = [
            ArtworkChange(
                requested_id=requested_id,
                artwork_id=ref.artwork_id,
                state=ref.state,
                blurhash=ref.blurhash,
            )
            for requested_id, ref in refs.items()
        ]
        if changes:
            self._call(lambda: sink(changes), "on_artwork_changes")

    async def _interested_aliases(self, notified: list[uuid.UUID]) -> list[uuid.UUID]:
        """Alias (p. ej. un `V`) de los ids avisados que alguna sesión tiene anotados.

        El aviso llega por la superviviente `R`, pero la sesión anotó el alias que se le sirvió;
        sin releer el alias, el hub no encuentra a quién entregar (D-252, 2.4). Un alias sin
        interés no se relee (C3). Un fallo de la consulta no debe perder el lote principal.
        """
        if self._read_artwork_aliases is None or self._artwork_interest is None:
            return []
        already = set(notified)
        found: dict[uuid.UUID, None] = {}
        try:
            for start in range(0, len(notified), MAX_PENDING_ARTWORK_IDS):
                room = MAX_PENDING_ARTWORK_IDS - len(found)
                if room <= 0:
                    break
                chunk = notified[start : start + MAX_PENDING_ARTWORK_IDS]
                for alias in await self._read_artwork_aliases(chunk, room):
                    if alias not in already:
                        found[alias] = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("No se pudieron leer los alias de carátulas (%s)", type(exc).__name__)
            return []
        if not found:
            return []
        interested = self._artwork_interest.sessions_matching(found)
        wanted = set().union(*interested.values())
        return [alias for alias in found if alias in wanted]

    def _on_artwork_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        artwork_id = parse_artwork_payload(payload)
        if artwork_id is None:
            self._log_invalid(ARTWORK_CHANNEL)
            return
        if len(self._pending_artwork_ids) >= MAX_PENDING_ARTWORK_IDS:
            self._log_invalid(ARTWORK_CHANNEL)
            return
        self._pending_artwork_ids[artwork_id] = None
        self._artwork_wakeup.set()

    async def _run_connection_loop(self) -> None:
        delay = RECONNECT_INITIAL_DELAY_SECONDS
        needs_resync = False
        while True:
            connection = None
            try:
                connection = await self._connect()
                self._connection_lost.clear()
                connection.add_termination_listener(self._on_connection_lost)
                await connection.add_listener(DOWNLOADS_CHANNEL, self._on_downloads)
                await connection.add_listener(PROGRESS_CHANNEL, self._on_progress_message)
                if self._read_artwork is not None:
                    await connection.add_listener(ARTWORK_CHANNEL, self._on_artwork_message)
                if self._read_imports is not None:
                    await connection.add_listener(IMPORTS_CHANNEL, self._on_import_message)
                if self._read_account_links is not None:
                    await connection.add_listener(
                        ACCOUNT_LINKS_CHANNEL, self._on_account_link_message
                    )
                if self._read_personalization is not None:
                    await connection.add_listener(
                        PERSONALIZATION_CHANNEL, self._on_personalization_message
                    )
                if self._read_mix_invalidations is not None:
                    await connection.add_listener(
                        PERSONALIZATION_MIXES_CHANNEL, self._on_mix_invalidation_message
                    )
                if self._read_existing_users is not None:
                    await connection.add_listener(SCROBBLING_CHANNEL, self._on_scrobbling_message)
                if self._read_loved_sync is not None:
                    await connection.add_listener(LOVED_SYNC_CHANNEL, self._on_loved_sync_message)
                if self._on_scheduler_changed is not None:
                    await connection.add_listener(SCHEDULER_CHANNEL, self._on_scheduler_message)
                if self._on_account_event is not None:
                    await connection.add_listener(
                        ACCOUNT_EVENTS_CHANNEL, self._on_account_event_message
                    )
            except asyncio.CancelledError:
                await self._close(connection)
                raise
            except Exception as exc:
                # El texto de una excepción de conexión puede llevar el host o
                # el usuario; sólo el tipo.
                logger.warning(
                    "No se pudo abrir la escucha de avisos (%s); se reintenta en %.0f s",
                    type(exc).__name__,
                    delay,
                )
                await self._close(connection)
                needs_resync = True
                await self._sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX_DELAY_SECONDS)
                continue

            delay = RECONNECT_INITIAL_DELAY_SECONDS
            if self._on_listening is not None:
                self._call(self._on_listening, "on_listening")
            if needs_resync:
                self._call(self._on_reconnect, "on_reconnect")
            try:
                await self._wait_until_lost(connection)
            finally:
                await self._close(connection)
            logger.warning("Se perdió la conexión de escucha; se reconecta")
            needs_resync = True
            await self._sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_DELAY_SECONDS)

    async def _wait_until_lost(self, connection: Any) -> None:
        """Vuelve cuando la conexión se cierra o deja de contestar al ping.

        El ping es un `SELECT 1` suelto (protocolo simple, sin transacción):
        no retiene la cola de avisos.
        """
        while True:
            try:
                await asyncio.wait_for(
                    self._connection_lost.wait(), timeout=self._ping_interval_seconds
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                await asyncio.wait_for(
                    connection.execute("SELECT 1", timeout=self._ping_timeout_seconds),
                    timeout=self._ping_timeout_seconds,
                )
            except Exception as exc:
                logger.warning(
                    "La conexión de escucha no contesta al ping (%s)", type(exc).__name__
                )
                return

    def _on_connection_lost(self, _connection: object) -> None:
        self._connection_lost.set()

    def _on_downloads(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        if not is_valid_downloads_payload(payload):
            self._log_invalid(DOWNLOADS_CHANNEL)
            return
        self._call(self._on_downloads_changed, "on_downloads_changed")

    def _on_progress_message(
        self, _connection: object, _pid: int, _channel: str, payload: str
    ) -> None:
        notice = parse_progress_payload(payload)
        if notice is None:
            self._log_invalid(PROGRESS_CHANNEL)
            return
        self._call(lambda: self._on_progress(notice), "on_progress")

    def _call(self, callback: Callable[[], None], name: str) -> None:
        try:
            callback()
        except Exception as exc:
            logger.error("Falló el callback %s del listener (%s)", name, type(exc).__name__)

    def _log_invalid(self, channel: str) -> None:
        now = self._monotonic()
        last = self._last_invalid_logged_at.get(channel)
        if last is not None and now - last < _INVALID_LOG_INTERVAL_SECONDS:
            return
        self._last_invalid_logged_at[channel] = now
        # Sin el payload ni su texto: lo controla quien publique.
        logger.warning("Aviso inválido descartado en el canal %s", channel)

    @staticmethod
    async def _close(connection: Any) -> None:
        if connection is None:
            return
        try:
            await connection.close(timeout=CLOSE_TIMEOUT_SECONDS)
        except Exception as exc:
            # Un `close()` sin plazo sobre un socket muerto no vuelve nunca;
            # `terminate()` suelta el socket sin esperar al servidor.
            logger.debug("Error al cerrar la conexión de escucha (%s)", type(exc).__name__)
            try:
                connection.terminate()
            except Exception as terminate_exc:
                logger.debug(
                    "Error al terminar la conexión de escucha (%s)", type(terminate_exc).__name__
                )
