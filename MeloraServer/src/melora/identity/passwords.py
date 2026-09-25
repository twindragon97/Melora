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
import os
from dataclasses import dataclass, field
from pathlib import Path

import argon2
from argon2 import exceptions as argon2_exceptions

from melora.platform.config import load_dotenv_into_environ
from melora.platform.errors import ConfigurationError, WeakPasswordError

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
    settings = PasswordHashingSettings(
        memory_kib=int(os.environ.get(MEMORY_KIB_ENV, str(_DEFAULT_MEMORY_KIB))),
        time_cost=int(os.environ.get(TIME_COST_ENV, str(_DEFAULT_TIME_COST))),
        parallelism=int(os.environ.get(PARALLELISM_ENV, str(_DEFAULT_PARALLELISM))),
        max_concurrency=int(
            os.environ.get(MAX_CONCURRENCY_ENV, str(_DEFAULT_MAX_CONCURRENCY))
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

    async def verify(self, password: str, phc_hash: str) -> bool:
        """`True` si `password` coincide con `phc_hash`; `False` si no.

        Comparte semáforo con `hash`: verificar es tan caro como hashear, y
        dos atacantes no deben poder saturar la memoria del proceso con
        intentos de login mientras un hashing legítimo (registro, cambio de
        contraseña) espera turno.
        """
        async with self._semaphore:
            try:
                return await asyncio.to_thread(self._hasher.verify, phc_hash, password)
            except argon2_exceptions.VerifyMismatchError:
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


def validate_password_policy(password: str) -> None:
    """Política de ADR-0006 §4: longitud 10-256, sin reglas de composición,
    rechazo de contraseñas triviales.

    Nunca incluye `password` en el mensaje de la excepción: quien la capture
    (bootstrap del Owner, y más adelante registro) puede repetir el mensaje
    en un log sin arriesgar la credencial.
    """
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
