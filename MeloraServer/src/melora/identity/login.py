"""Login: verificación de credenciales y emisión de sesión (M3 §3).

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí. La capa
HTTP (`interfaces/http/routes/auth.py`) traduce el cuerpo de la petición a
`LoginCredentials` y el `LoginResult` de `LoginService.attempt_login` a
`problem+json`; este módulo no conoce el transporte.

Cómo se cumplen los seis requisitos de no divulgación de
`docs/specifications/m3-login.md` §3.4:

- **R1/R2** (cuerpo y cabeceras idénticos): `LoginResult` solo distingue
  `LoginSuccess` de `LoginFailed`. Usuario inexistente, contraseña
  incorrecta y cuenta no activa producen exactamente el mismo `LoginFailed`;
  la capa HTTP no tiene forma de saber cuál ocurrió.
- **R3** (coste de verificación equivalente): cuando el usuario no existe,
  se verifica igual la contraseña recibida contra `self._decoy_hash`, una
  cadena PHC de referencia calculada **al construir el `LoginService`**
  (con los parámetros vigentes, a partir de un valor aleatorio), antes de
  que exista ninguna comparación real. Nunca se decide por la existencia de
  la fila antes de terminar ese hashing.
- **R4** (tiempo indistinguible): consecuencia directa de R3 — exactamente
  una verificación de Argon2id en los tres caminos de fallo, sin ninguna
  rama que se salte el hashing. Medido en `tests/integration/test_login.py`.
- **R5** (el retardo no distingue): `FailedLoginTracker` cuenta por
  `lower(trim(username))` **enviado**, exista o no la cuenta.
- **R6** (nada de secretos por otra vía): este módulo nunca pasa la
  contraseña, el hash PHC ni el access token a `logging`. Quién registra
  qué es responsabilidad de la capa HTTP.

**Cómo se cumple "al arrancar" (R3) sin `await` en `create_app()`**
(revisión de código de M3, A1): la cadena señuelo se calculaba antes de
forma perezosa, en el primer intento de login del proceso, protegida por un
`asyncio.Lock`. Medido: la primera petición contra un usuario inexistente
pagaba **dos** verificaciones de Argon2id (una para calcular el señuelo, una
para compararlo) frente a **una** para un usuario existente con contraseña
incorrecta — una diferencia de decenas de milisegundos que revela, con una
sola petición contra una instancia recién arrancada, si una cuenta existe.
Ahora `self._decoy_hash` se calcula en `__init__`, con
`Argon2PasswordHasher.hash_sync` (bloqueante, sin semáforo ni hilo aparte):
ninguna petición real puede llegar antes de que `LoginService` exista, así
que ninguna paga nunca ese coste. `create_app()` sigue siendo síncrona; lo
que cambia es que el hashing de arranque también lo es, en vez de estar
oculto detrás de un `await` que solo se pagaba la primera vez.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Union

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.passwords import Argon2PasswordHasher
from melora.identity.tokens import build_refresh_token, generate_refresh_secret, hash_refresh_token
from melora.platform.config import RefreshTokenSettings
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

# 256 bits de entropía (ADR-0006 §5), codificados en base64url sin relleno.
_ACCESS_TOKEN_ENTROPY_BYTES = 32

_UNKNOWN_DEVICE_NAME = "Unknown device"
_KNOWN_PLATFORMS = frozenset({"android", "ios", "windows", "macos", "linux"})
_UNKNOWN_PLATFORM = "unknown"

# §3.5: ventana deslizante de 1h, umbral en el fallo 11, tope de memoria.
_FAILED_LOGIN_WINDOW_SECONDS = 3600.0
_FAILED_LOGIN_DELAY_THRESHOLD = 11
_FAILED_LOGIN_MAX_DELAY_SECONDS = 10.0
_FAILED_LOGIN_MAX_TRACKED_ACCOUNTS = 10_000

_SELECT_USER_BY_USERNAME_SQL = text(
    "SELECT id, username, display_name, password_hash, status, credential_state "
    "FROM app_user WHERE lower(username) = lower(:username)"
)
_SELECT_USER_BY_ID_SQL = text("SELECT id, username, display_name FROM app_user WHERE id = :id")
_UPDATE_PASSWORD_HASH_SQL = text(
    "UPDATE app_user SET password_hash = :password_hash, updated_at = :now WHERE id = :id"
)
# `created_at` lo sella **la base**, no este proceso. Es el testigo del que
# `owner_break_glass` deriva "el Owner ha entrado", y su ancla es
# `audit_event.occurred_at`, que sella PostgreSQL. Mientras lo escribia Python,
# el predicado `created_at > occurred_at` comparaba dos relojes y un desfase
# ordinario (NTP, un contenedor pausado y restaurado) rompia la garantia por
# los dos lados: con el api atrasado el consumo no se veia nunca y el tope de
# 24 h no se activaba; con el api adelantado una sesion anterior al reset podia
# contar como consumo y dejar al Owner fuera un dia entero. Hallazgo de los dos
# gates de M5b.
#
# El resto de instantes de la fila siguen siendo del reloj de este proceso
# porque son plazos que el se calcula (`expires_at`, `absolute_expires_at`) y
# nadie los resta de `created_at`.
_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, device_id, remember_device, created_at, last_seen_at, expires_at, "
    "absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, :access_token_expires_at, "
    ":device_name, :platform, :device_id, :remember_device, now(), :now, "
    ":expires_at, :absolute_expires_at)"
)

# El primer `refresh_token` de la familia (M4 §4.2 paso 3, aplicado a la
# emisión inicial en vez de a una rotación): `status='active'` desde el
# principio, sin `used_at`/`revoked_at` -- nadie lo ha presentado todavía.
_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', :now, :expires_at)"
)


#: D-96. Se revoca la sesión anterior **del mismo usuario en el mismo
#: aparato** al entrar: una fila por dispositivo, que es lo que el owner pidió
#: tras ver dos entradas de su mismo PC en la lista.
_REASON_SUPERSEDED_BY_SAME_DEVICE = "superseded_by_same_device"

_MAX_DEVICE_ID_LENGTH = 128

_REVOKE_SAME_DEVICE_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND device_id = :device_id AND revoked_at IS NULL "
    "RETURNING id"
)

# Revocar una sesión son **dos** escrituras, siempre juntas: la sesión y su
# familia de refresh tokens. `identity/sessions.py` lo declara invariante del
# módulo y lo centraliza; `identity/refresh.py` replica la misma pareja.
# Esta era la cuarta revocación del sistema y la única que hacía solo una
# mitad -- lo encontró la revisión de M5.
#
# No era un agujero de acceso: el refresco comprueba que la sesión siga viva
# y la rechaza igual. Lo que quedaba roto era el **estado**: filas con
# `status='active'` colgando de sesiones muertas, para siempre, y sin el
# motivo que explica por qué murieron. Quien confíe luego en `status` como
# fuente de verdad -- la auditoría de M5b, una limpieza, una consulta de
# operador -- leería tokens vivos de sesiones que no existen.
_REVOKE_SAME_DEVICE_FAMILY_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, "
    "revoke_reason = :reason "
    "WHERE session_id = ANY(:session_ids) AND status <> 'revoked'"
)


def normalize_device_id(device_id: str | None) -> str | None:
    """El identificador tal cual, o `None` si no vino o no es utilizable.

    No se valida su forma más allá de la longitud: lo genera el cliente y
    cualquier cadena estable sirve. Lo que **no** puede es venir vacía, porque
    una cadena vacía compartida por todos los clientes que "no tienen"
    identificador los convertiría a todos en el mismo aparato -- y entonces
    cada login de cualquier plataforma cerraría la sesión de las demás.
    """
    trimmed = (device_id or "").strip()
    if not trimmed or len(trimmed) > _MAX_DEVICE_ID_LENGTH:
        return None
    return trimmed


def normalize_device_name(device_name: str | None) -> str:
    """`"Unknown device"` si falta o queda vacío tras recortar (§3.1)."""
    trimmed = (device_name or "").strip()
    return trimmed if trimmed else _UNKNOWN_DEVICE_NAME


def normalize_platform(platform: str | None) -> str:
    """El valor tal cual si está en el conjunto cerrado; `"unknown"` si no.

    Nunca rechaza: un valor fuera del conjunto cerrado es un cliente futuro
    legítimo, no una petición inválida (ADR-0011 §1, evolución aditiva).
    """
    candidate = (platform or "").strip().lower()
    return candidate if candidate in _KNOWN_PLATFORMS else _UNKNOWN_PLATFORM


def generate_access_token() -> str:
    """Token opaco de 256 bits de un CSPRNG, base64url sin relleno (43 caracteres)."""
    raw = secrets.token_bytes(_ACCESS_TOKEN_ENTROPY_BYTES)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def hash_access_token(access_token: str) -> bytes:
    """SHA-256 del token en claro: es lo único que persiste `session` (§3.2).

    UTF-8 y no ASCII: un token legítimo solo tiene caracteres ASCII y su
    digest es idéntico con los dos códecs, pero lo que llega aquí es una
    cadena arbitraria de quien llama. Con `ascii`, un solo carácter fuera
    del rango levantaba `UnicodeEncodeError` -- que nadie captura -- y
    convertía un token mal formado en un `500`. Hallazgo de la revisión de
    M4, reproducido contra el servidor real.
    Aquí el camino es más ancho que en el refresh: el token sale de la
    cabecera `Authorization`, que el servidor ASGI decodifica como latin-1,
    así que cualquier byte alto del atacante llegaba como carácter no ASCII
    y tumbaba **cualquier** endpoint autenticado.
    """
    return hashlib.sha256(access_token.encode("utf-8")).digest()


def progressive_delay_seconds(failure_count: int) -> float:
    """Retardo tras el fallo número `failure_count` en la ventana (§3.5).

    Sin retardo hasta el fallo 10 (incluido). Desde el 11, crece
    exponencialmente hasta un tope de 10 s: fallo 11 -> 0,5 s; 12 -> 1 s;
    13 -> 2 s; 15 -> 8 s; 16 en adelante -> 10 s (tabla literal de la
    especificación).

    **Desviación documentada**: la especificación escribe la fórmula como
    `min(0,5 s × 2^(k−10), 10 s)`, que para `k=11` da 1 s, no los 0,5 s de su
    propia tabla de ejemplos. Esta función sigue la **tabla**
    (los valores concretos que la especificación fija uno a uno), con el
    exponente `k−11`, porque son los números inequívocos y los que un
    operador esperaría ver; la fórmula del párrafo tiene una errata de un
    fallo en el exponente.
    """
    if failure_count < _FAILED_LOGIN_DELAY_THRESHOLD:
        return 0.0
    exponent = failure_count - _FAILED_LOGIN_DELAY_THRESHOLD
    return min(0.5 * (2**exponent), _FAILED_LOGIN_MAX_DELAY_SECONDS)


class FailedLoginTracker:
    """Contador de fallos por cuenta, ventana deslizante de 1h (§3.5).

    Clave: `lower(trim(username))` **enviado**, exista o no la cuenta (R5):
    si solo contara cuentas reales, el propio retardo sería un oráculo de
    existencia y rompería R4 por la puerta de atrás.

    Sin bloqueo duro: solo alimenta `progressive_delay_seconds`. Acotado con
    expulsión LRU (`_FAILED_LOGIN_MAX_TRACKED_ACCOUNTS`) para que un
    atacante no agote la memoria del proceso enviando nombres de usuario
    distintos.
    """

    __slots__ = ("_window_seconds", "_max_tracked_accounts", "_entries")

    def __init__(
        self,
        *,
        window_seconds: float = _FAILED_LOGIN_WINDOW_SECONDS,
        max_tracked_accounts: int = _FAILED_LOGIN_MAX_TRACKED_ACCOUNTS,
    ) -> None:
        self._window_seconds = window_seconds
        self._max_tracked_accounts = max_tracked_accounts
        self._entries: OrderedDict[str, list[float]] = OrderedDict()

    @staticmethod
    def _key(username: str) -> str:
        return username.strip().lower()

    def _live_timestamps(self, key: str, now: float) -> list[float]:
        return [
            timestamp
            for timestamp in self._entries.get(key, [])
            if now - timestamp < self._window_seconds
        ]

    def record_failure(self, username: str, *, now: float | None = None) -> int:
        """Registra un fallo para `username` y devuelve el recuento en la ventana."""
        now = time.monotonic() if now is None else now
        key = self._key(username)
        timestamps = self._live_timestamps(key, now)
        timestamps.append(now)
        self._entries[key] = timestamps
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_tracked_accounts:
            self._entries.popitem(last=False)
        return len(timestamps)

    def reset(self, username: str) -> None:
        """Un login correcto borra el contador de esa cuenta (§3.5, "Reinicio")."""
        self._entries.pop(self._key(username), None)

    def failure_count(self, username: str, *, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        return len(self._live_timestamps(self._key(username), now))


@dataclass(frozen=True, slots=True)
class LoginCredentials:
    """Entrada ya validada por la capa HTTP (longitudes, valores por defecto).

    `device_name` y `platform` llegan ya normalizados
    (`normalize_device_name`/`normalize_platform`): este módulo no repite esa
    normalización.
    """

    username: str
    password: str = field(repr=False)
    remember_device: bool
    device_name: str
    platform: str
    #: D-96: identificador que **genera el cliente**, no derivado del
    #: aparato. `None` cuando el cliente no lo manda -- uno antiguo, o uno
    #: que no pudo guardarlo. Es opcional por obligación: ADR-0011 §5
    #: prohíbe convertir un campo opcional en obligatorio dentro de una
    #: mayor de API.
    device_id: str | None = None


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: uuid.UUID
    username: str
    display_name: str
    # D-105: sólo informa. 'must_change' lo deja un break-glass; el servidor no restringe nada por él,
    # lo muestra para que el cliente pueda pedir el cambio. El valor por omisión 'ok' existe para
    # `issue_session_for_new_user`, que construye el usuario autenticado sin leer el estado de la base.
    credential_state: str = "ok"


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """Los dos tokens que devuelve un login correcto (M4 §7.1).

    Contrato aditivo sobre M3: `refresh_token`/`refresh_expires_in` son
    nuevos, `session_id`/`access_token`/`expires_in` no cambian.
    """

    session_id: uuid.UUID
    access_token: str = field(repr=False)
    expires_in: int
    refresh_token: str = field(repr=False)
    refresh_expires_in: int


@dataclass(frozen=True, slots=True)
class LoginSuccess:
    user: AuthenticatedUser
    session: IssuedSession


@dataclass(frozen=True, slots=True)
class LoginFailed:
    """Único resultado de fallo posible: R1 exige que la causa sea indistinguible.

    Usuario inexistente, contraseña incorrecta y cuenta con
    `status != 'active'` construyen todos este mismo tipo, sin ningún campo
    que delate cuál ocurrió.
    """


LoginResult = Union[LoginSuccess, LoginFailed]


class LoginService:
    """Orquesta un intento de login: verificación, retardo y sesión (§3).

    Una instancia por proceso `api` (como `Argon2PasswordHasher`): el
    semáforo de concurrencia de Argon2id y el contador de fallos por cuenta
    solo son una propiedad real del proceso si los comparte toda petición.
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        hasher: Argon2PasswordHasher,
        access_token_ttl_seconds: int,
        refresh_token_settings: RefreshTokenSettings,
        session_absolute_max_days_remembered: int,
        failed_login_tracker: FailedLoginTracker | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], "asyncio.Future[None]"] | None = None,
    ) -> None:
        self._engine = engine
        self._hasher = hasher
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._refresh_token_settings = refresh_token_settings
        self._session_absolute_max_days_remembered = session_absolute_max_days_remembered
        self._failed_login_tracker = failed_login_tracker or FailedLoginTracker()
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep or asyncio.sleep
        # R3/R4 (M3 §3.4, revisión de código A1): calculada ansiosamente
        # aquí, antes de que este `LoginService` pueda atender ninguna
        # petición real, para que ninguna la pague en caliente. Ver el
        # docstring del módulo para la medición que motivó el cambio.
        self._decoy_hash: str = hasher.hash_sync(secrets.token_urlsafe(32))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def attempt_login(self, credentials: LoginCredentials) -> LoginResult:
        """Punto de entrada único: nunca deja escapar por qué falló un intento."""
        try:
            return await self._attempt_login(credentials)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar el login: la base de datos no respondió."
            ) from exc

    async def _attempt_login(self, credentials: LoginCredentials) -> LoginResult:
        username = credentials.username.strip()

        async with self._engine.connect() as connection:
            row = (
                await connection.execute(_SELECT_USER_BY_USERNAME_SQL, {"username": username})
            ).mappings().first()

        if row is None:
            # R3: se verifica igual, contra una cadena de referencia, y se
            # descarta el resultado. Nunca se decide por la existencia de la
            # fila antes de terminar el hashing.
            await self._hasher.verify(credentials.password, self._decoy_hash)
            return await self._reject(username)

        password_matches = await self._hasher.verify(credentials.password, row["password_hash"])
        account_is_active = row["status"] == "active"

        if not (password_matches and account_is_active):
            return await self._reject(username)

        # Rehash en línea (ADR-0006 §4): solo en el mismo login correcto.
        if self._hasher.needs_rehash(row["password_hash"]):
            await self._rehash_password(row["id"], credentials.password)

        self._failed_login_tracker.reset(username)
        session = await self._issue_session(row, credentials)
        return LoginSuccess(
            user=AuthenticatedUser(
                id=row["id"],
                username=row["username"],
                display_name=row["display_name"],
                credential_state=row["credential_state"],
            ),
            session=session,
        )

    async def issue_session_for_new_user(
        self, user_id: uuid.UUID, credentials: LoginCredentials
    ) -> LoginSuccess:
        """Abre la sesión de una cuenta recién creada (registro por invitación,
        M24a-3 S5b) con la misma emisión que un login, sin verificar contraseña:
        el servicio de registro ya la ha fijado. Solo usa `credentials` para los
        datos de dispositivo; no toca el rastreador de fallos ni el rehash.
        """
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(_SELECT_USER_BY_ID_SQL, {"id": user_id})
                ).mappings().first()
            if row is None:
                raise DatabaseUnavailableError(
                    "No se pudo abrir la sesión: la cuenta recién creada no existe."
                )
            session = await self._issue_session(row, credentials)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo abrir la sesión: la base de datos no respondió."
            ) from exc
        return LoginSuccess(
            user=AuthenticatedUser(
                id=row["id"], username=row["username"], display_name=row["display_name"]
            ),
            session=session,
        )

    async def _reject(self, username: str) -> LoginFailed:
        failure_count = self._failed_login_tracker.record_failure(username)
        delay = progressive_delay_seconds(failure_count)
        if delay > 0:
            await self._sleep(delay)
        return LoginFailed()

    async def _rehash_password(self, user_id: uuid.UUID, password: str) -> None:
        new_hash = await self._hasher.hash(password)
        async with self._engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _UPDATE_PASSWORD_HASH_SQL,
                    {"password_hash": new_hash, "now": self._now(), "id": user_id},
                )

    def _refresh_ttl(self, remember_device: bool) -> timedelta:
        """Misma tabla que `identity/refresh.py:RefreshService._refresh_ttl`
        (M4 §5): 90 días deslizantes marcado, 24h sin marcar. No se reutiliza
        esa función porque vive en otro servicio con otro ciclo de vida, pero
        la fórmula es deliberadamente la misma -- las dos leen los mismos
        `RefreshTokenSettings`.
        """
        if remember_device:
            return timedelta(days=self._refresh_token_settings.remembered_ttl_days)
        return timedelta(hours=self._refresh_token_settings.session_ttl_hours)

    def _session_absolute_expires_at(self, now: datetime, remember_device: bool) -> datetime:
        """El tope duro de la sesión, fijado una sola vez, al iniciar sesión
        (§5, §2.1): 180 días marcado, 24h sin marcar -- coinciden con el
        refresh TTL sin marcar a propósito, la propia tabla de §5 los fija
        iguales para ese caso.
        """
        if remember_device:
            return now + timedelta(days=self._session_absolute_max_days_remembered)
        return now + timedelta(hours=self._refresh_token_settings.session_ttl_hours)

    async def _issue_session(
        self, row: RowMapping, credentials: LoginCredentials
    ) -> IssuedSession:
        access_token = generate_access_token()
        access_token_hash = hash_access_token(access_token)
        session_id = uuid.uuid4()
        now = self._now()
        access_token_expires_at = now + timedelta(seconds=self._access_token_ttl_seconds)

        # §2.1/§5: el tope absoluto se fija ahora, de una vez; `expires_at`
        # (cuándo muere la sesión entera) es el mínimo de ese tope y el TTL
        # del refresh recién emitido -- misma fórmula que usa la rotación
        # (`identity/refresh.py:_issue_new_pair`) para recalcularla después.
        absolute_expires_at = self._session_absolute_expires_at(
            now, credentials.remember_device
        )
        session_expires_at = min(
            now + self._refresh_ttl(credentials.remember_device), absolute_expires_at
        )

        refresh_token_id = uuid.uuid4()
        refresh_secret = generate_refresh_secret()
        refresh_token_plain = build_refresh_token(session_id, refresh_secret)
        refresh_token_expires_at = session_expires_at

        async with self._engine.connect() as connection:
            async with connection.begin():
                if credentials.device_id is not None:
                    # D-96, dentro de la **misma transacción** que el alta:
                    # si se hiciera antes y el alta fallara, el usuario se
                    # quedaría sin la sesión vieja y sin la nueva.
                    #
                    # La condición lleva `user_id` además de `device_id`, y
                    # esa es la decisión que importa: con la clave simple,
                    # dos usuarios del mismo PC se expulsarían mutuamente al
                    # entrar, que en un servidor doméstico compartido -- el
                    # caso de uso del producto -- es un fallo de aislamiento
                    # multiusuario, no una molestia.
                    superseded = (
                        await connection.execute(
                            _REVOKE_SAME_DEVICE_SQL,
                            {
                                "now": now,
                                "reason": _REASON_SUPERSEDED_BY_SAME_DEVICE,
                                "user_id": row["id"],
                                "device_id": credentials.device_id,
                            },
                        )
                    ).scalars().all()
                    if superseded:
                        await connection.execute(
                            _REVOKE_SAME_DEVICE_FAMILY_SQL,
                            {
                                "now": now,
                                "reason": _REASON_SUPERSEDED_BY_SAME_DEVICE,
                                "session_ids": list(superseded),
                            },
                        )
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": row["id"],
                        "access_token_hash": access_token_hash,
                        "access_token_expires_at": access_token_expires_at,
                        "device_name": credentials.device_name,
                        "platform": credentials.platform,
                        "device_id": credentials.device_id,
                        "remember_device": credentials.remember_device,
                        "now": now,
                        "expires_at": session_expires_at,
                        "absolute_expires_at": absolute_expires_at,
                    },
                )
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    {
                        "id": refresh_token_id,
                        "session_id": session_id,
                        "token_hash": hash_refresh_token(refresh_token_plain),
                        "now": now,
                        "expires_at": refresh_token_expires_at,
                    },
                )
        return IssuedSession(
            session_id=session_id,
            access_token=access_token,
            expires_in=self._access_token_ttl_seconds,
            refresh_token=refresh_token_plain,
            refresh_expires_in=int((refresh_token_expires_at - now).total_seconds()),
        )
