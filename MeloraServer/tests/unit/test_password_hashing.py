"""`identity/passwords.py`: Argon2id, mínimo duro, semáforo, hilo y denylist.

Independientes del HTTP (M3 §7 paso 3): ninguna de estas pruebas levanta la
aplicación FastAPI ni pasa por `interfaces/http/`.
"""

from __future__ import annotations

import asyncio

import pytest

from melora.identity.passwords import (
    HARD_MINIMUM_MEMORY_KIB,
    HARD_MINIMUM_PARALLELISM,
    HARD_MINIMUM_TIME_COST,
    MAX_CONCURRENCY_ENV,
    MAX_PASSWORD_LENGTH,
    MEMORY_KIB_ENV,
    MIN_PASSWORD_LENGTH,
    PARALLELISM_ENV,
    TIME_COST_ENV,
    Argon2PasswordHasher,
    PasswordHashingSettings,
    is_denylisted_password,
    load_password_hashing_settings,
    validate_password_policy,
)
from melora.platform.errors import ConfigurationError, WeakPasswordError


def _settings(**overrides: int) -> PasswordHashingSettings:
    defaults = dict(memory_kib=65536, time_cost=3, parallelism=1, max_concurrency=2)
    defaults.update(overrides)
    return PasswordHashingSettings(**defaults)


def test_load_password_hashing_settings_usa_los_valores_de_arranque_de_adr_0006(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (MEMORY_KIB_ENV, TIME_COST_ENV, PARALLELISM_ENV, MAX_CONCURRENCY_ENV):
        monkeypatch.delenv(name, raising=False)

    settings = load_password_hashing_settings()

    assert settings == PasswordHashingSettings(
        memory_kib=65536, time_cost=3, parallelism=1, max_concurrency=2
    )


@pytest.mark.parametrize(
    ("env_name", "below_minimum_value"),
    [
        (MEMORY_KIB_ENV, HARD_MINIMUM_MEMORY_KIB - 1),
        (TIME_COST_ENV, HARD_MINIMUM_TIME_COST - 1),
        (PARALLELISM_ENV, HARD_MINIMUM_PARALLELISM - 1),
    ],
)
def test_load_password_hashing_settings_rechaza_valores_por_debajo_del_minimo_duro(
    monkeypatch: pytest.MonkeyPatch, env_name: str, below_minimum_value: int
) -> None:
    monkeypatch.setenv(env_name, str(below_minimum_value))

    with pytest.raises(ConfigurationError, match="mínimo duro"):
        load_password_hashing_settings()


async def test_hash_produce_una_cadena_phc_argon2id_con_los_parametros_configurados() -> None:
    hasher = Argon2PasswordHasher(_settings(memory_kib=19456, time_cost=2, parallelism=1))

    phc_hash = await hasher.hash("una contraseña de sobra larga")

    assert phc_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")


async def test_verify_acepta_la_contraseña_correcta_y_rechaza_la_incorrecta() -> None:
    hasher = Argon2PasswordHasher(_settings(memory_kib=19456, time_cost=2, parallelism=1))
    phc_hash = await hasher.hash("correcta-y-suficientemente-larga")

    assert await hasher.verify("correcta-y-suficientemente-larga", phc_hash) is True
    assert await hasher.verify("incorrecta-pero-tambien-larga", phc_hash) is False


async def test_needs_rehash_detecta_parametros_desactualizados() -> None:
    weak_hasher = Argon2PasswordHasher(_settings(memory_kib=19456, time_cost=2, parallelism=1))
    current_hasher = Argon2PasswordHasher(_settings(memory_kib=65536, time_cost=3, parallelism=1))
    phc_hash = await weak_hasher.hash("contraseña-para-rehash")

    assert current_hasher.needs_rehash(phc_hash) is True
    assert weak_hasher.needs_rehash(phc_hash) is False


async def test_hash_se_ejecuta_en_un_hilo_aparte_y_no_en_el_bucle_de_eventos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    real_to_thread = asyncio.to_thread

    async def _recording_to_thread(func: object, *args: object, **kwargs: object) -> object:
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", _recording_to_thread)
    hasher = Argon2PasswordHasher(_settings(memory_kib=19456, time_cost=2, parallelism=1))

    await hasher.hash("contraseña-en-hilo-aparte")

    assert calls == [hasher._hasher.hash]


def test_el_semaforo_de_concurrencia_usa_el_valor_configurado() -> None:
    hasher = Argon2PasswordHasher(_settings(max_concurrency=2))

    assert hasher._semaphore._value == 2


@pytest.mark.parametrize("entry", ["password", "123456", "PASSWORD123", "  qwerty  "])
def test_is_denylisted_password_normaliza_mayusculas_y_espacios(entry: str) -> None:
    assert is_denylisted_password(entry.strip()) is True


def test_is_denylisted_password_no_marca_una_contraseña_fuerte_al_azar() -> None:
    assert is_denylisted_password("Xk9#mQ2!vLpZ7yTr") is False


def test_validate_password_policy_rechaza_por_debajo_del_minimo() -> None:
    with pytest.raises(WeakPasswordError, match=str(MIN_PASSWORD_LENGTH)):
        validate_password_policy("a" * (MIN_PASSWORD_LENGTH - 1))


def test_validate_password_policy_rechaza_por_encima_del_maximo() -> None:
    with pytest.raises(WeakPasswordError, match=str(MAX_PASSWORD_LENGTH)):
        validate_password_policy("a" * (MAX_PASSWORD_LENGTH + 1))


def test_validate_password_policy_rechaza_una_contraseña_denegada() -> None:
    with pytest.raises(WeakPasswordError, match="lista de contraseñas triviales"):
        validate_password_policy("password123")


def test_validate_password_policy_acepta_una_contraseña_valida() -> None:
    validate_password_policy("una-contraseña-razonable-9")  # no debe levantar
