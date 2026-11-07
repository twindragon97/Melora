"""Hash y verificación de contraseñas con Argon2id (ADR-0006 §4).

Reglas que este módulo implementa, todas de `docs/specifications/m3-login.md`
§2:

- Parámetros configurables por instancia, con un **mínimo duro** por debajo
  del cual el servidor se niega a arrancar (`ConfigurationError`).
- Verificación en un hilo aparte (`asyncio.to_thread`), nunca en el bucle de
  eventos: 200-500 ms de Argon2id en el bucle bloquearía todas las
  peticiones del proceso.
- Concurrencia de verificación acotada por un semáforo: 64 MiB por
  verificación no admite N simultáneas en un mini-PC o un NAS.
- Rehash en línea: `needs_rehash` compara la cadena PHC guardada contra los
  parámetros vigentes.
- Política de contraseña (longitud 10-256, lista de denegación de
  contraseñas triviales), independiente del transporte HTTP.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import argon2
from argon2 import exceptions as argon2_exceptions

from melora.platform.config import load_dotenv_into_environ, parse_int_env
from melora.platform.errors import ConfigurationError, WeakPasswordError

logger = logging.getLogger(__name__)

_ENV_PREFIX = "MELORA_PASSWORD_"

MEMORY_KIB_ENV = f"{_ENV_PREFIX}ARGON2_MEMORY_KIB"
TIME_COST_ENV = f"{_ENV_PREFIX}ARGON2_TIME_COST"
PARALLELISM_ENV = f"{_ENV_PREFIX}ARGON2_PARALLELISM"
MAX_CONCURRENCY_ENV = f"{_ENV_PREFIX}HASH_MAX_CONCURRENCY"

# Valores de arranque de ADR-0006 §4.
_DEFAULT_MEMORY_KIB = 65536
_DEFAULT_TIME_COST = 3
_DEFAULT_PARALLELISM = 1
_DEFAULT_MAX_CONCURRENCY = 2

# Mínimo duro vigente de OWASP para Argon2id (M3 §2.1). Por debajo, el
# servidor no arranca: bajarlo en silencio es exactamente el fallo que este
# mínimo existe para evitar.
HARD_MINIMUM_MEMORY_KIB = 19456
HARD_MINIMUM_TIME_COST = 2
HARD_MINIMUM_PARALLELISM = 1

_HASH_LENGTH_BYTES = 32
_SALT_LENGTH_BYTES = 16

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256

_DENYLIST_PATH = Path(__file__).resolve().parent / "common_passwords.txt"


@dataclass(frozen=True, slots=True)
class PasswordHashingSettings:
    """Parámetros de Argon2id vigentes en esta instancia."""

    memory_kib: int
    time_cost: int
    parallelism: int
    max_concurrency: int


def _validate_hard_minimum(settings: PasswordHashingSettings) -> None:
    if settings.memory_kib < HARD_MINIMUM_MEMORY_KIB:
        raise ConfigurationError(
            f"{MEMORY_KIB_ENV}={settings.memory_kib} está por debajo del "
            f"mínimo duro ({HARD_MINIMUM_MEMORY_KIB} KiB, OWASP para "
            "Argon2id). El servidor no arranca con un coste de hashing tan "
            "bajo."
        )
    if settings.time_cost < HARD_MINIMUM_TIME_COST:
        raise ConfigurationError(
            f"{TIME_COST_ENV}={settings.time_cost} está por debajo del "
            f"mínimo duro ({HARD_MINIMUM_TIME_COST})."
        )
    if settings.parallelism < HARD_MINIMUM_PARALLELISM:
        raise ConfigurationError(
            f"{PARALLELISM_ENV}={settings.parallelism} está por debajo del "
            f"mínimo duro ({HARD_MINIMUM_PARALLELISM})."
        )


def load_password_hashing_settings() -> PasswordHashingSettings:
    """Construye `PasswordHashingSettings`, cargando `.env` antes si hace falta.

    Independiente de `platform.config.Settings` por el mismo motivo que
    `HandshakeSettings`: se necesita antes de que las credenciales de base de
    datos estén garantizadas, y acoplarla habría vuelto obligatorio ese
    contexto para una decisión que no depende de él.
    """
    load_dotenv_into_environ()
    # `parse_int_env` (revisión de código de M3, A4): antes era `int(...)`
    # crudo, y `MELORA_PASSWORD_ARGON2_MEMORY_KIB=abc` reventaba con un
    # `ValueError` sin contexto en vez de un `ConfigurationError` claro.
    #
    # `minimum=None` en `memory_kib`/`time_cost`/`parallelism`: su rango
    # válido ya lo decide `_validate_hard_minimum`, con su propio mensaje
    # "mínimo duro" (el que importa aquí, porque nombra el mínimo de
    # seguridad de ADR-0006 §4, no un mínimo aritmético genérico). Un
    # segundo mínimo aquí solo conseguiría que un valor como `0` lo cazara
    # el camino equivocado, con un mensaje que no dice nada del porqué. Solo
    # `max_concurrency` no tiene otro validador después: ese sí lleva su
    # propio mínimo aquí.
    # `or` y no el segundo argumento de `get`: una variable **presente pero
    # vacía** tiene que contar como ausente. `docker-compose.yml` pasa estos
    # cuatro como "${VAR:-}", porque una plantilla no puede expresar "esta
    # variable no existe", y con `get(name, default)` esa cadena vacía llegaba
    # como valor y `parse_int_env` la rechazaba: el contenedor entraba en bucle
    # de reinicio con "no es un entero válido" (2026-09-30). Mismo criterio que
    # `platform/config.py:_optional`.
    settings = PasswordHashingSettings(
        memory_kib=parse_int_env(
            MEMORY_KIB_ENV, os.environ.get(MEMORY_KIB_ENV) or str(_DEFAULT_MEMORY_KIB)
        ),
        time_cost=parse_int_env(
            TIME_COST_ENV, os.environ.get(TIME_COST_ENV) or str(_DEFAULT_TIME_COST)
        ),
        parallelism=parse_int_env(
            PARALLELISM_ENV, os.environ.get(PARALLELISM_ENV) or str(_DEFAULT_PARALLELISM)
        ),
        max_concurrency=parse_int_env(
            MAX_CONCURRENCY_ENV,
            os.environ.get(MAX_CONCURRENCY_ENV) or str(_DEFAULT_MAX_CONCURRENCY),
            minimum=1,
        ),
    )
    _validate_hard_minimum(settings)
    return settings


class Argon2PasswordHasher:
    """Hashea y verifica contraseñas con Argon2id, fuera del bucle de eventos.

    Cada instancia lleva su propio semáforo: crear una por proceso (no una
    por petición) es lo que hace del límite de concurrencia una propiedad
    real del proceso, no un número que cada llamada ignora.
    """

    def __init__(self, settings: PasswordHashingSettings) -> None:
        self._settings = settings
        self._hasher = argon2.PasswordHasher(
            time_cost=settings.time_cost,
            memory_cost=settings.memory_kib,
            parallelism=settings.parallelism,
            hash_len=_HASH_LENGTH_BYTES,
            salt_len=_SALT_LENGTH_BYTES,
            type=argon2.Type.ID,
        )
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)

    @property
    def settings(self) -> PasswordHashingSettings:
        return self._settings

    async def hash(self, password: str) -> str:
        """Cadena PHC completa. Nunca se ejecuta en el bucle de eventos."""
        async with self._semaphore:
            return await asyncio.to_thread(self._hasher.hash, password)

    def hash_sync(self, password: str) -> str:
        """Como `hash`, pero bloqueante: sin semáforo ni hilo aparte.

        Solo para el arranque, antes de servir ninguna petición (la cadena
        señuelo de R3, `identity/login.py`): en ese momento no hay tráfico
        que proteger del bucle de eventos, y la construcción del
        `LoginService` tiene que ser síncrona (Uvicorn invoca `create_app()`
        con `factory=True`, sin `await` posible; ver el docstring de
        `identity/login.py`). Fuera de arranque, usa `hash()`.
        """
        return self._hasher.hash(password)

    async def verify(self, password: str, phc_hash: str) -> bool:
        """`True` si `password` coincide con `phc_hash`; `False` si no.

        Comparte semáforo con `hash`: verificar es tan caro como hashear, y
        dos atacantes no deben poder saturar la memoria del proceso con
        intentos de login mientras un hashing legítimo (registro, cambio de
        contraseña) espera turno.

        Un `password_hash` corrupto o de otro algoritmo también cuenta como
        "no coincide", no como un fallo del servidor (revisión de código de
        M3, A3): sin esto, `argon2` propaga `InvalidHashError`/
        `VerificationError` hasta `LoginService.attempt_login`, que solo
        traduce `OSError`/`SQLAlchemyError`, y el camino de credenciales
        respondía `500`. Se registra porque es justo el tipo de problema que
        un operador necesita saber (un hash corrupto en la base), pero nunca
        con la contraseña ni el hash de por medio.
        """
        async with self._semaphore:
            try:
                return await asyncio.to_thread(self._hasher.verify, phc_hash, password)
            except argon2_exceptions.VerifyMismatchError:
                return False
            except UnicodeEncodeError:
                # Un sustituto suelto (`"\ud800"` en el JSON) no se codifica en UTF-8: ninguna contraseña
                # guardada puede coincidir, porque `hash` rechaza lo mismo por politica. Sin registro: el
                # mensaje de la excepcion citaria la contraseña.
                return False
            except (
                argon2_exceptions.VerificationError,
                argon2_exceptions.InvalidHashError,
            ) as exc:
                logger.warning(
                    "No se pudo verificar un password_hash (formato inesperado, "
                    "no una contraseña incorrecta): %s",
                    exc,
                )
                return False

    def needs_rehash(self, phc_hash: str) -> bool:
        """`True` si `phc_hash` no usa los parámetros vigentes de esta instancia.

        Sin E/S: compara la cadena PHC contra `self._settings`, no contra la
        base de datos. Quien llama decide cuándo guardar el rehash (en el
        mismo login correcto, nunca antes de verificar).
        """
        return self._hasher.check_needs_rehash(phc_hash)


@functools.lru_cache(maxsize=1)
def _denylisted_passwords() -> frozenset[str]:
    lines = _DENYLIST_PATH.read_text(encoding="utf-8").splitlines()
    return frozenset(
        line.strip().lower() for line in lines if line.strip() and not line.startswith("#")
    )


def is_denylisted_password(password: str) -> bool:
    """`True` si `password`, normalizada a minúsculas, está en la lista de denegación."""
    return password.lower() in _denylisted_passwords()


_PRODUCT_NAME = "melora"


def validate_password_policy(password: str, *, instance_name: str | None = None) -> None:
    """Política de ADR-0006 §4: longitud 10-256, sin reglas de composición,
    rechazo de contraseñas triviales y del nombre del producto o de la
    instancia como subcadena.

    Nunca incluye `password` en el mensaje de la excepción: quien la capture
    (bootstrap del Owner, y más adelante registro) puede repetir el mensaje
    en un log sin arriesgar la credencial.

    **Por qué el nombre del producto/instancia y no reglas de composición**
    (auditoría de seguridad de M3, A6; conservar este razonamiento aquí):

    - La contraseña del Owner es la primera credencial de la instancia y la
      de mayor privilegio, y su defensa online es deliberadamente débil
      (ADR-0006 §11): sin bloqueo duro, solo un retardo progresivo de hasta
      10 s (`identity/login.py:progressive_delay_seconds`), y el límite por
      IP es evadible por un atacante distribuido.
    - `melora`, `melora2077`, `melora123` o el nombre de esta instancia son
      literalmente el primer diccionario que probaría quien sabe que aquí
      corre Melora -- y lo sabe, porque el producto se anuncia en el propio
      handshake (`GET /api/v1/server`). La lista de contraseñas comunes no
      cubre esto: `melora2077` la pasa limpiamente.
    - El coste de este rechazo es trivial y no produce los falsos rechazos
      molestos de las reglas de composición (mayúsculas/dígitos/símbolos),
      que la propia auditoría descarta como teatro que solo empuja a
      contraseñas como `Melora2026!`. Por eso esto es **subcadena, nada
      más**: ninguna regla de composición se añade aquí.
    """
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        # Un sustituto suelto no se codifica: `argon2.hash` lanzaria y la peticion acabaria en 500.
        raise WeakPasswordError("La contraseña contiene caracteres no válidos.") from None
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(
            f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres."
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPasswordError(
            f"La contraseña no puede superar los {MAX_PASSWORD_LENGTH} caracteres."
        )
    if is_denylisted_password(password):
        raise WeakPasswordError(
            "La contraseña está en la lista de contraseñas triviales más comunes."
        )
    normalized = password.lower()
    if _PRODUCT_NAME in normalized:
        raise WeakPasswordError(
            "La contraseña no puede contener el nombre del producto ('melora')."
        )
    if instance_name and instance_name.strip().lower() in normalized:
        raise WeakPasswordError(
            "La contraseña no puede contener el nombre de esta instancia."
        )
