"""`identity/login.py`: lógica pura del login, sin HTTP ni base de datos (M3 §7 paso 5).

Cubre las piezas de dominio que no necesitan una base real: normalización de
`device_name`/`platform`, el token opaco, y `FailedLoginTracker` /
`progressive_delay_seconds` -- el corazón de R5 (§3.4) y de la tabla de
retardo de §3.5.
"""

from __future__ import annotations

import base64

from melora.identity.login import (
    FailedLoginTracker,
    LoginCredentials,
    LoginFailed,
    LoginService,
    generate_access_token,
    hash_access_token,
    normalize_device_name,
    normalize_platform,
    progressive_delay_seconds,
)
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.platform.config import RefreshTokenSettings

_TEST_REFRESH_TOKEN_SETTINGS = RefreshTokenSettings(
    grace_seconds=10, remembered_ttl_days=90, session_ttl_hours=24
)


def test_normalize_device_name_usa_unknown_device_si_falta_o_queda_vacio() -> None:
    assert normalize_device_name(None) == "Unknown device"
    assert normalize_device_name("") == "Unknown device"
    assert normalize_device_name("   ") == "Unknown device"


def test_normalize_device_name_conserva_el_valor_recortado() -> None:
    assert normalize_device_name("  Pixel 7  ") == "Pixel 7"


def test_normalize_platform_acepta_el_conjunto_cerrado_en_minusculas() -> None:
    for platform in ("android", "ios", "windows", "macos", "linux"):
        assert normalize_platform(platform.upper()) == platform


def test_normalize_platform_nunca_rechaza_un_valor_desconocido() -> None:
    """ADR-0011 §1: evolución aditiva, un cliente futuro no debe romperse."""
    assert normalize_platform("playstation") == "unknown"
    assert normalize_platform(None) == "unknown"
    assert normalize_platform("") == "unknown"


def test_generate_access_token_tiene_43_caracteres_base64url_sin_relleno() -> None:
    token = generate_access_token()

    assert len(token) == 43
    assert "=" not in token
    # Decodifica sin error: es base64url válido de 32 bytes (256 bits).
    padded = token + "=" * (-len(token) % 4)
    assert len(base64.urlsafe_b64decode(padded)) == 32


def test_generate_access_token_no_repite_valores() -> None:
    tokens = {generate_access_token() for _ in range(1000)}
    assert len(tokens) == 1000


def test_hash_access_token_es_sha256_del_token_en_claro() -> None:
    import hashlib

    token = "un-token-de-prueba"
    assert hash_access_token(token) == hashlib.sha256(token.encode("ascii")).digest()


def test_progressive_delay_sigue_la_tabla_literal_de_la_especificacion() -> None:
    """§3.5: fallo 11 -> 0,5 s; 12 -> 1 s; 13 -> 2 s; 15 -> 8 s; 16+ -> 10 s."""
    assert progressive_delay_seconds(1) == 0.0
    assert progressive_delay_seconds(10) == 0.0
    assert progressive_delay_seconds(11) == 0.5
    assert progressive_delay_seconds(12) == 1.0
    assert progressive_delay_seconds(13) == 2.0
    assert progressive_delay_seconds(15) == 8.0
    assert progressive_delay_seconds(16) == 10.0
    assert progressive_delay_seconds(100) == 10.0


def test_failed_login_tracker_cuenta_por_identificador_normalizado() -> None:
    tracker = FailedLoginTracker()

    first = tracker.record_failure("Some.User")
    second = tracker.record_failure("  some.user  ")

    assert (first, second) == (1, 2)


def test_failed_login_tracker_cuenta_exista_o_no_la_cuenta() -> None:
    """R5: la clave es el identificador enviado, no una comprobación contra la base."""
    tracker = FailedLoginTracker()

    for _ in range(11):
        count = tracker.record_failure("no-existe-en-ningun-sitio")

    assert count == 11
    assert progressive_delay_seconds(count) == 0.5


def test_failed_login_tracker_reset_borra_el_contador_de_esa_cuenta() -> None:
    tracker = FailedLoginTracker()
    for _ in range(10):
        tracker.record_failure("cuenta-atacada")

    tracker.reset("cuenta-atacada")

    assert tracker.record_failure("cuenta-atacada") == 1


def test_failed_login_tracker_reset_no_afecta_a_otras_cuentas() -> None:
    tracker = FailedLoginTracker()
    tracker.record_failure("cuenta-a")
    tracker.record_failure("cuenta-b")
    tracker.record_failure("cuenta-b")

    tracker.reset("cuenta-a")

    assert tracker.failure_count("cuenta-b") == 2


def test_failed_login_tracker_expira_la_ventana_deslizante() -> None:
    tracker = FailedLoginTracker(window_seconds=60.0)
    tracker.record_failure("cuenta-vieja", now=0.0)

    # 61 s después, fuera de la ventana de 1h... probamos con una ventana
    # corta para no depender de tiempo real: a los 61 s ya caducó.
    count = tracker.record_failure("cuenta-vieja", now=61.0)

    assert count == 1  # el fallo de `now=0.0` ya no cuenta


def test_failed_login_tracker_expulsa_la_cuenta_menos_usada_al_superar_el_tope() -> None:
    tracker = FailedLoginTracker(max_tracked_accounts=2)
    tracker.record_failure("cuenta-1", now=0.0)
    tracker.record_failure("cuenta-2", now=0.0)
    tracker.record_failure("cuenta-3", now=0.0)  # expulsa "cuenta-1" (LRU)

    assert tracker.failure_count("cuenta-1", now=0.0) == 0
    assert tracker.failure_count("cuenta-2", now=0.0) == 1
    assert tracker.failure_count("cuenta-3", now=0.0) == 1


# ---------------------------------------------------------------------------
# R3: coste de verificación equivalente, mecánicamente (sin base de datos).
# ---------------------------------------------------------------------------


class _FakeResult:
    """Imita `CursorResult.mappings().first()` para un `SELECT` sin filas."""

    def mappings(self) -> "_FakeResult":
        return self

    def first(self) -> None:
        return None


class _FakeConnection:
    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, _statement: object, _params: object = None) -> _FakeResult:
        return _FakeResult()


class _FakeEngine:
    """Motor falso: el `SELECT` de `identity/login.py` nunca encuentra una fila.

    No implementa `begin()` a propósito: si `LoginService` llegara a
    intentar escribir (rehash o sesión) para un usuario inexistente, esta
    prueba debe romper con un `AttributeError` claro, no colarse en
    silencio.
    """

    def connect(self) -> _FakeConnection:
        return _FakeConnection()

    async def dispose(self) -> None:
        return None


class _VerifyCountingHasher:
    """Envuelve un `Argon2PasswordHasher` real y cuenta cuántas veces se verifica."""

    def __init__(self, inner: Argon2PasswordHasher) -> None:
        self._inner = inner
        self.verify_calls: list[str] = []

    async def hash(self, password: str) -> str:
        return await self._inner.hash(password)

    def hash_sync(self, password: str) -> str:
        return self._inner.hash_sync(password)

    async def verify(self, password: str, phc_hash: str) -> bool:
        self.verify_calls.append(phc_hash)
        return await self._inner.verify(password, phc_hash)

    def needs_rehash(self, phc_hash: str) -> bool:
        return self._inner.needs_rehash(phc_hash)


async def test_R3_verifies_against_a_decoy_hash_when_the_user_does_not_exist() -> None:
    """R3 (§3.4): sin fila que comparar, se hashea igual contra una referencia.

    Con `_FakeEngine` nunca hay fila -- todo intento de login "existe" es
    imposible -- así que si `LoginService` alguna vez decidiera por la
    existencia de la fila antes de terminar el hashing, esta prueba lo
    vería como cero llamadas a `verify`.
    """
    counting_hasher = _VerifyCountingHasher(
        Argon2PasswordHasher(PasswordHashingSettings(19456, 2, 1, 2))
    )
    service = LoginService(
        engine=_FakeEngine(),
        hasher=counting_hasher,
        access_token_ttl_seconds=900,
        refresh_token_settings=_TEST_REFRESH_TOKEN_SETTINGS,
        session_absolute_max_days_remembered=180,
    )
    credentials = LoginCredentials(
        username="no-existe-en-ningun-sitio",
        password="cualquier-contraseña-larga-9",
        remember_device=False,
        device_name="Unknown device",
        platform="unknown",
    )

    result = await service.attempt_login(credentials)
    await service.aclose()

    assert isinstance(result, LoginFailed)
    assert len(counting_hasher.verify_calls) == 1
    # La cadena de referencia no es la contraseña recibida, ni un hash vacío:
    # es una cadena PHC de verdad, calculada con los parámetros vigentes.
    assert counting_hasher.verify_calls[0].startswith("$argon2id$")
