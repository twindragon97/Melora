"""`POST /api/v1/auth/login` (M3 §3): contrato, límites y no divulgación.

Contra `melora_ci`, sobre la app ASGI real (`httpx.ASGITransport`), sin
Uvicorn. La política de Argon2id se fuerza al mínimo duro válido
(19456 KiB / t=2 / p=1) por velocidad de la suite: sigue siendo Argon2id de
verdad, no un doble ni un `monkeypatch` del hasher, así que el coste medido
en R4 es el coste real de producción, solo que más barato.
"""

from __future__ import annotations

import hashlib
import logging
import statistics
import time
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.login import LoginCredentials, LoginService, LoginSuccess
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.identity.refresh import hash_refresh_token
from melora.interfaces.http.app import create_app
from melora.interfaces.http.rate_limit import (
    RATE_LIMIT_REMAINING_HEADER,
    RETRY_AFTER_HEADER,
)
from melora.interfaces.http.response_headers import REQUEST_ID_HEADER
from melora.platform.config import RefreshTokenSettings, Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION

# Mismos valores por defecto que `platform/config.py:load_refresh_token_settings`
# (§4.3/§5): los `LoginService` que esta suite construye a mano, fuera de
# `create_app()`, necesitan pasarlos explícitamente desde la corrección que
# hizo que el login emita refresh token (M4 §7.1).
_TEST_REFRESH_TOKEN_SETTINGS = RefreshTokenSettings(
    grace_seconds=10, remembered_ttl_days=90, session_ttl_hours=24
)
_TEST_SESSION_ABSOLUTE_MAX_DAYS_REMEMBERED = 180

_FAST_HASHING_ENV = {
    "MELORA_PASSWORD_ARGON2_MEMORY_KIB": "19456",
    "MELORA_PASSWORD_ARGON2_TIME_COST": "2",
    "MELORA_PASSWORD_ARGON2_PARALLELISM": "1",
    "MELORA_PASSWORD_HASH_MAX_CONCURRENCY": "4",
}

_TEST_HASHER = Argon2PasswordHasher(
    PasswordHashingSettings(memory_kib=19456, time_cost=2, parallelism=1, max_concurrency=4)
)

_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, :password_hash, 'listener', :status, "
    f":now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, {TEST_DIGEST_VERSION})"
)


@pytest.fixture(autouse=True)
def _fast_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in _FAST_HASHING_ENV.items():
        monkeypatch.setenv(name, value)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _unique_username(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


async def _insert_user(
    settings: Settings, *, username: str, password: str, status: str = "active"
) -> uuid.UUID:
    user_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    password_hash = await _TEST_HASHER.hash(password)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_APP_USER_SQL,
                    {
                        "id": user_id,
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                        "password_hash": password_hash,
                        "status": status,
                        "now": now,
                    },
                )
    finally:
        await engine.dispose()
    return user_id


async def _fetch_session(settings: Settings, session_id: uuid.UUID) -> dict[str, object] | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT access_token_hash, access_token_expires_at, created_at, "
                    "device_name, platform, remember_device, expires_at, absolute_expires_at "
                    "FROM session WHERE id = :id"
                ),
                {"id": session_id},
            )
            row = result.mappings().first()
            return dict(row) if row is not None else None
    finally:
        await engine.dispose()


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def _login_body(username: str, password: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"username": username, "password": password}
    body.update(overrides)
    return body


async def _login_service_only_app(test_db_env: Settings) -> tuple[object, LoginService]:
    """App creada solo para acceder a su `LoginService` sin pasar por HTTP.

    Necesario para las pruebas que exigen más de 5 peticiones a la misma
    cuenta (el límite por IP de 5/min las bloquearía antes de llegar al
    fallo 11 que interesa a R5).
    """
    app = create_app(settings=test_db_env)
    return app, app.state.login_service


# ---------------------------------------------------------------------------
# Contrato básico: éxito, y las tres causas de fallo por separado.
# ---------------------------------------------------------------------------


async def test_successful_login_returns_the_documented_contract(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post("/api/v1/auth/login", json=_login_body(username, password))

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    assert len(body["access_token"]) == 43
    assert body["user"]["username"] == username
    assert body["user"]["display_name"] == username
    # M4 §7.1: cambio aditivo sobre M3 -- `refresh_token`/`refresh_expires_in`
    # son nuevos. El conjunto sigue siendo exacto a propósito (revisión de
    # código, corrección posterior al paso 5 de M4 §9): esta prueba existe
    # para que nadie añada un campo a la respuesta del login sin darse
    # cuenta, y relajarla a "contiene al menos" le quitaría ese propósito.
    assert set(body.keys()) == {
        "access_token", "token_type", "expires_in", "refresh_token",
        "refresh_expires_in", "session_id", "user",
    }
    # Conjunto exacto a proposito: una clave nueva en `user` rompe aqui, porque este cuerpo es el contrato que
    # consume el cliente instalado. Al anadir una, se anade tambien aqui -- no se relaja la comprobacion.
    # `credential_state` (M25 P6, D-105) informa de que hay que cambiar la contrasena; no restringe nada.
    assert set(body["user"].keys()) == {"id", "username", "display_name", "credential_state"}
    assert isinstance(body["refresh_token"], str) and body["refresh_token"]
    # Sin `remember_device` en la petición (por defecto `False`): 24h (§5).
    assert body["refresh_expires_in"] == 24 * 3600
    assert response.headers["Cache-Control"] == "no-store"
    await app.state.login_service.aclose()


async def test_successful_login_is_bound_to_a_real_session_row(test_db_env: Settings) -> None:
    """§8.1 punto 3: la fila existe, su hash coincide, y `expires_in` no miente."""
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post("/api/v1/auth/login", json=_login_body(username, password))

    body = response.json()
    session_row = await _fetch_session(test_db_env, uuid.UUID(body["session_id"]))
    await app.state.login_service.aclose()

    assert session_row is not None
    assert bytes(session_row["access_token_hash"]) == hashlib.sha256(
        body["access_token"].encode("ascii")
    ).digest()
    actual_ttl = (
        session_row["access_token_expires_at"] - session_row["created_at"]
    ).total_seconds()
    assert abs(actual_ttl - body["expires_in"]) < 2
    assert session_row["device_name"] == "Unknown device"
    assert session_row["platform"] == "unknown"
    assert session_row["remember_device"] is False


async def test_login_persists_device_name_and_platform_and_remember_device(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json=_login_body(
                username,
                password,
                remember_device=True,
                device_name="Pixel 7",
                platform="ANDROID",
            ),
        )

    session_row = await _fetch_session(
        test_db_env, uuid.UUID(response.json()["session_id"])
    )
    await app.state.login_service.aclose()

    assert session_row["device_name"] == "Pixel 7"
    assert session_row["platform"] == "android"
    assert session_row["remember_device"] is True


# ---------------------------------------------------------------------------
# M4 §7.1/§5: el login emite el par completo, y "Remember this device" da
# caducidades distintas de verdad -- corrección posterior al paso 5 de M4 §9
# (el login no emitía refresh token, y `session.expires_at`/
# `absolute_expires_at` no se calculaban según `remember_device`).
# ---------------------------------------------------------------------------


async def test_login_issues_a_refresh_token_with_the_documented_contract(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post("/api/v1/auth/login", json=_login_body(username, password))
    await app.state.login_service.aclose()

    body = response.json()
    refresh_token = body["refresh_token"]
    # Misma forma que §4.1: `"<session_id sin guiones>.<secreto>"`.
    prefix, _, secret = refresh_token.partition(".")
    assert prefix == uuid.UUID(body["session_id"]).hex
    assert len(secret) == 43
    # Solo el hash de la cadena completa persiste -- se comprueba contra la
    # tabla real, no contra un doble.
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT session_id, status FROM refresh_token WHERE token_hash = :hash"
                    ),
                    {"hash": hash_refresh_token(refresh_token)},
                )
            ).mappings().first()
    finally:
        await engine.dispose()
    assert row is not None
    assert row["status"] == "active"
    assert str(row["session_id"]) == body["session_id"]


async def test_remember_device_false_gives_a_twenty_four_hour_session(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json=_login_body(username, password, remember_device=False),
        )
    body = response.json()
    session_row = await _fetch_session(test_db_env, uuid.UUID(body["session_id"]))
    await app.state.login_service.aclose()

    assert body["refresh_expires_in"] == 24 * 3600
    session_ttl = (session_row["expires_at"] - session_row["created_at"]).total_seconds()
    absolute_ttl = (
        session_row["absolute_expires_at"] - session_row["created_at"]
    ).total_seconds()
    assert abs(session_ttl - 24 * 3600) < 2
    assert abs(absolute_ttl - 24 * 3600) < 2


async def test_remember_device_true_gives_a_ninety_day_session_with_a_180_day_cap(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json=_login_body(username, password, remember_device=True),
        )
    body = response.json()
    session_row = await _fetch_session(test_db_env, uuid.UUID(body["session_id"]))
    await app.state.login_service.aclose()

    assert body["refresh_expires_in"] == 90 * 24 * 3600
    session_ttl = (session_row["expires_at"] - session_row["created_at"]).total_seconds()
    absolute_ttl = (
        session_row["absolute_expires_at"] - session_row["created_at"]
    ).total_seconds()
    # `expires_at` es `min(refresh_ttl, absolute_expires_at)` (§2.1/§5): con
    # 90 días de refresh y 180 de tope, el mínimo es el refresh -- distinto
    # del caso sin marcar, donde los dos coinciden en 24h.
    assert abs(session_ttl - 90 * 24 * 3600) < 2
    assert abs(absolute_ttl - 180 * 24 * 3600) < 2
    assert session_ttl != absolute_ttl


async def test_a_real_login_refresh_token_rotates_successfully_end_to_end(
    test_db_env: Settings,
) -> None:
    """La prueba de extremo a extremo que cierra el ciclo: login por HTTP,
    el refresh token que devuelve la respuesta real (nunca fabricado a mano
    en el dominio), rotado con éxito contra `/auth/refresh`. Sin esta prueba,
    un login que nunca emitiera refresh token seguía pasando toda la suite de
    M4 -- las pruebas de `/auth/refresh` fabrican sus propios tokens
    directamente en la base, sin pasar por el login real.
    """
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        login_response = await client.post(
            "/api/v1/auth/login", json=_login_body(username, password)
        )
        assert login_response.status_code == 200
        login_body = login_response.json()

        refresh_response = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": login_body["refresh_token"]}
        )
    await app.state.login_service.aclose()

    assert refresh_response.status_code == 200
    refresh_body = refresh_response.json()
    assert refresh_body["session_id"] == login_body["session_id"]
    assert refresh_body["access_token"] != login_body["access_token"]
    assert refresh_body["refresh_token"] != login_body["refresh_token"]
    assert refresh_response.headers["Cache-Control"] == "no-store"


async def test_wrong_password_is_rejected(test_db_env: Settings) -> None:
    username = _unique_username("owner")
    await _insert_user(test_db_env, username=username, password="la-correcta-y-larga-9")
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login", json=_login_body(username, "la-incorrecta-y-larga-9")
        )

    assert response.status_code == 401
    assert response.json()["code"] == "auth.invalid_credentials"
    await app.state.login_service.aclose()


async def test_nonexistent_user_is_rejected(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json=_login_body(_unique_username("no-existe"), "cualquier-cosa-larga-9"),
        )

    assert response.status_code == 401
    assert response.json()["code"] == "auth.invalid_credentials"
    await app.state.login_service.aclose()


async def test_disabled_account_is_rejected_even_with_the_correct_password(
    test_db_env: Settings,
) -> None:
    username = _unique_username("disabled")
    password = "la-correcta-y-larga-9"
    await _insert_user(test_db_env, username=username, password=password, status="disabled")
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post("/api/v1/auth/login", json=_login_body(username, password))

    assert response.status_code == 401
    assert response.json()["code"] == "auth.invalid_credentials"
    await app.state.login_service.aclose()


async def test_username_out_of_range_is_a_validation_error_not_a_failed_attempt(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login", json=_login_body("   ", "cualquier-cosa-larga-9")
        )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    await app.state.login_service.aclose()


# ---------------------------------------------------------------------------
# Rehash en línea (ADR-0006 §4): la única escritura del camino de
# credenciales que no se ejercitaba (revisión de código de M3, A7 punto 1).
# ---------------------------------------------------------------------------


async def test_login_rehashes_a_password_with_outdated_hashing_parameters(
    test_db_env: Settings,
) -> None:
    """Un `password_hash` con parámetros antiguos se sustituye en el mismo login.

    `identity/login.py:_attempt_login` llama a `_rehash_password` cuando
    `hasher.needs_rehash(row["password_hash"])` es verdadero -- pero nunca
    antes de verificar la contraseña, y solo en el mismo login correcto
    (ADR-0006 §4).
    """
    username = _unique_username("rehash")
    password = "una-contraseña-de-sobra-larga-9"
    # Parámetros deliberadamente distintos de `_FAST_HASHING_ENV` (el que usa
    # el `LoginService` que construye `create_app()` en esta suite): un
    # `time_cost` distinto ya hace que `needs_rehash` sea verdadero.
    outdated_hasher = Argon2PasswordHasher(
        PasswordHashingSettings(memory_kib=19456, time_cost=3, parallelism=1, max_concurrency=2)
    )
    outdated_hash = await outdated_hasher.hash(password)
    assert _TEST_HASHER.needs_rehash(outdated_hash) is True  # confirma la premisa de la prueba

    user_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_APP_USER_SQL,
                    {
                        "id": user_id,
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                        "password_hash": outdated_hash,
                        "status": "active",
                        "now": now,
                    },
                )
    finally:
        await engine.dispose()

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        response = await client.post("/api/v1/auth/login", json=_login_body(username, password))
    await app.state.login_service.aclose()

    assert response.status_code == 200

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            stored_hash = await connection.scalar(
                text("SELECT password_hash FROM app_user WHERE id = :id"), {"id": user_id}
            )
    finally:
        await engine.dispose()

    assert stored_hash != outdated_hash
    assert _TEST_HASHER.needs_rehash(stored_hash) is False
    assert await _TEST_HASHER.verify(password, stored_hash) is True


# ---------------------------------------------------------------------------
# R1/R2: las tres causas de fallo son indistinguibles.
# ---------------------------------------------------------------------------


async def test_R1_R2_the_three_failure_causes_are_indistinguishable(
    test_db_env: Settings,
) -> None:
    active_username = _unique_username("owner")
    disabled_username = _unique_username("disabled")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=active_username, password=password)
    await _insert_user(
        test_db_env, username=disabled_username, password=password, status="disabled"
    )
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        wrong_password = await client.post(
            "/api/v1/auth/login",
            json=_login_body(active_username, "una-contraseña-incorrecta-9"),
        )
        nonexistent_user = await client.post(
            "/api/v1/auth/login",
            json=_login_body(_unique_username("fantasma"), password),
        )
        disabled_account = await client.post(
            "/api/v1/auth/login", json=_login_body(disabled_username, password)
        )
    await app.state.login_service.aclose()

    responses = [wrong_password, nonexistent_user, disabled_account]
    for response in responses:
        assert response.status_code == 401

    def _body_without_request_id(response: httpx.Response) -> dict[str, object]:
        body = dict(response.json())
        body.pop("request_id", None)
        return body

    bodies = [_body_without_request_id(response) for response in responses]
    assert bodies[0] == bodies[1] == bodies[2]

    # R2: mismas cabeceras y mismos valores, salvo `X-Request-Id` y los
    # contadores `RateLimit-*` (dependen del uso, no del resultado).
    ignored_headers = {REQUEST_ID_HEADER.lower(), "ratelimit-remaining", "ratelimit-reset"}

    def _relevant_headers(response: httpx.Response) -> dict[str, str]:
        return {
            key.lower(): value
            for key, value in response.headers.items()
            if key.lower() not in ignored_headers
        }

    header_sets = [_relevant_headers(response) for response in responses]
    assert header_sets[0] == header_sets[1] == header_sets[2]


# ---------------------------------------------------------------------------
# R4: tiempo indistinguible entre usuario inexistente y contraseña incorrecta.
# ---------------------------------------------------------------------------


async def test_R4_timing_is_indistinguishable_between_nonexistent_user_and_wrong_password(
    test_db_env: Settings,
) -> None:
    """30 muestras de cada caso, cada una desde un `LoginService` **recién
    construido**; mediana ≤ 50 ms y ≤ 10 % de diferencia.

    Cada muestra de "contraseña incorrecta" usa una cuenta **real y
    distinta**: si reutilizara la misma cuenta 30 veces, el retardo
    progresivo de §3.5 (deliberado, a partir del fallo 11) contaminaría la
    medición que este requisito aísla. Cada muestra de "usuario inexistente"
    usa también un nombre distinto, por el mismo motivo.

    **Sin calentamiento, y un servicio nuevo por muestra** (revisión de
    código de M3, A1). La versión anterior de esta prueba construía **un
    único** `LoginService` para las 30 muestras y hacía una llamada de
    calentamiento antes de medir, con el argumento de que el coste de
    calcular la cadena señuelo "no debía filtrarse a la primera muestra" —
    eso ocultaba justo el hallazgo: calcularla de forma perezosa en el
    primer login hace que la primera petición real contra una instancia
    recién arrancada pague el doble de Argon2id si el usuario no existe (una
    vez para calcular la cadena, otra para compararla), y esa diferencia es
    indistinguible de este criterio si solo una de 30 muestras la paga — la
    mediana la absorbe. Construyendo un `LoginService` nuevo para cada
    muestra, las 30 muestras de "usuario inexistente" son todas, cada una,
    la primera petición real de su servicio: exactamente lo que mide la
    auditoría (8 arranques limpios, primera petición de cada uno).
    """
    password = "una-contraseña-de-sobra-larga-9"

    sample_count = 30
    real_usernames = [_unique_username(f"real-{i}") for i in range(sample_count)]
    for username in real_usernames:
        await _insert_user(test_db_env, username=username, password=password)
    nonexistent_usernames = [_unique_username(f"fantasma-{i}") for i in range(sample_count)]

    def _fresh_service() -> LoginService:
        return LoginService(
            engine=create_app_engine(test_db_env),
            hasher=_TEST_HASHER,
            access_token_ttl_seconds=900,
            refresh_token_settings=_TEST_REFRESH_TOKEN_SETTINGS,
            session_absolute_max_days_remembered=_TEST_SESSION_ABSOLUTE_MAX_DAYS_REMEMBERED,
        )

    nonexistent_durations: list[float] = []
    wrong_password_durations: list[float] = []
    for index in range(sample_count):
        nonexistent_credentials = LoginCredentials(
            username=nonexistent_usernames[index],
            password=password,
            remember_device=False,
            device_name="Unknown device",
            platform="unknown",
        )
        nonexistent_service = _fresh_service()
        start = time.perf_counter()
        await nonexistent_service.attempt_login(nonexistent_credentials)
        nonexistent_durations.append(time.perf_counter() - start)
        await nonexistent_service.aclose()

        wrong_password_credentials = LoginCredentials(
            username=real_usernames[index],
            password="esta-no-es-la-contraseña-correcta",
            remember_device=False,
            device_name="Unknown device",
            platform="unknown",
        )
        wrong_password_service = _fresh_service()
        start = time.perf_counter()
        await wrong_password_service.attempt_login(wrong_password_credentials)
        wrong_password_durations.append(time.perf_counter() - start)
        await wrong_password_service.aclose()

    median_nonexistent = statistics.median(nonexistent_durations)
    median_wrong_password = statistics.median(wrong_password_durations)
    difference = abs(median_nonexistent - median_wrong_password)
    smaller_median = min(median_nonexistent, median_wrong_password)

    assert difference <= 0.050, (
        f"diferencia de mediana {difference * 1000:.1f} ms supera el margen de 50 ms "
        f"(nonexistent={median_nonexistent * 1000:.1f} ms, "
        f"wrong_password={median_wrong_password * 1000:.1f} ms)"
    )
    assert difference <= 0.10 * smaller_median, (
        f"diferencia de mediana {difference * 1000:.1f} ms supera el 10 % de la "
        f"mediana menor ({smaller_median * 1000:.1f} ms)"
    )


# ---------------------------------------------------------------------------
# R5: el retardo progresivo cuenta sobre el identificador enviado, exista o no.
# ---------------------------------------------------------------------------


async def test_R5_progressive_delay_applies_to_a_nonexistent_account_too(
    test_db_env: Settings,
) -> None:
    """Si solo contara cuentas reales, el retardo sería un oráculo de existencia."""
    app = create_app(settings=test_db_env)
    login_service: LoginService = app.state.login_service
    username = _unique_username("fantasma-atacado")
    credentials = LoginCredentials(
        username=username,
        password="cualquier-cosa-larga-9",
        remember_device=False,
        device_name="Unknown device",
        platform="unknown",
    )

    durations: list[float] = []
    for _ in range(11):
        start = time.perf_counter()
        await login_service.attempt_login(credentials)
        durations.append(time.perf_counter() - start)
    await login_service.aclose()

    baseline = statistics.median(durations[:10])
    eleventh_attempt = durations[10]

    # Fallo 11 -> 0,5 s de retardo (§3.5). Margen generoso: exige que el
    # undécimo intento sea claramente más lento que la línea base, sin
    # depender de un umbral de milisegundos frágil en una máquina cargada.
    assert eleventh_attempt - baseline >= 0.35


async def test_R5_a_successful_login_resets_the_per_account_counter(
    test_db_env: Settings,
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-de-sobra-larga-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)
    login_service: LoginService = app.state.login_service

    wrong_credentials = LoginCredentials(
        username=username,
        password="incorrecta-y-larga-tambien-9",
        remember_device=False,
        device_name="Unknown device",
        platform="unknown",
    )
    for _ in range(10):
        await login_service.attempt_login(wrong_credentials)

    correct_credentials = LoginCredentials(
        username=username,
        password=password,
        remember_device=False,
        device_name="Unknown device",
        platform="unknown",
    )
    successful_result = await login_service.attempt_login(correct_credentials)
    assert isinstance(successful_result, LoginSuccess)

    # Si el contador no se hubiera reiniciado, este sería el fallo nº 11 y
    # llevaría 0,5 s de retardo.
    start = time.perf_counter()
    await login_service.attempt_login(wrong_credentials)
    duration = time.perf_counter() - start
    await login_service.aclose()

    assert duration < 0.35


# ---------------------------------------------------------------------------
# R6: nada de contraseñas, hashes ni tokens en el log.
# ---------------------------------------------------------------------------


async def test_R6_no_secret_leaks_into_logs_on_a_failed_login(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-que-no-debe-aparecer-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    with caplog.at_level(logging.DEBUG):
        async with _client(app) as client:
            response = await client.post(
                "/api/v1/auth/login",
                json=_login_body(username, "otra-contraseña-que-tampoco-debe-aparecer"),
            )
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert password not in caplog.text
    assert "otra-contraseña-que-tampoco-debe-aparecer" not in caplog.text
    assert "$argon2id$" not in caplog.text
    assert username in caplog.text  # R6: el username sí puede registrarse


async def test_R6_no_secret_leaks_into_logs_on_a_successful_login(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    username = _unique_username("owner")
    password = "una-contraseña-que-tampoco-debe-verse-9"
    await _insert_user(test_db_env, username=username, password=password)
    app = create_app(settings=test_db_env)

    with caplog.at_level(logging.DEBUG):
        async with _client(app) as client:
            response = await client.post(
                "/api/v1/auth/login", json=_login_body(username, password)
            )
    await app.state.login_service.aclose()

    assert response.status_code == 200
    access_token = response.json()["access_token"]
    assert password not in caplog.text
    assert access_token not in caplog.text
    assert "$argon2id$" not in caplog.text


# ---------------------------------------------------------------------------
# Límites de petición (§3.5): 5/min por IP.
# ---------------------------------------------------------------------------


async def test_ip_rate_limit_blocks_the_sixth_request_within_a_minute(
    test_db_env: Settings,
) -> None:
    """Cuenta **todas** las peticiones, incluidas las que fallan validación

    (§3.5): se usa un `username` en blanco para no pagar Argon2id ni tocar
    la base cinco veces, y comprobar que el propio middleware -- que envuelve
    toda la ruta -- ya cuenta antes de llegar a la lógica de dominio.
    """
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        for _ in range(5):
            allowed = await client.post(
                "/api/v1/auth/login", json=_login_body("   ", "cualquier-cosa-larga-9")
            )
            assert allowed.status_code == 422

        blocked = await client.post(
            "/api/v1/auth/login", json=_login_body("   ", "cualquier-cosa-larga-9")
        )
    await app.state.login_service.aclose()

    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    assert RETRY_AFTER_HEADER in blocked.headers
    assert blocked.headers[RATE_LIMIT_REMAINING_HEADER] == "0"


# ---------------------------------------------------------------------------
# §3.3: puerta de versión mínima de cliente. `/api/v1/auth/login` es su
# primera ruta de producción de verdad (revisión de código de M3, A7 punto
# 2): hasta ahora `426 client.too_old` solo se probaba contra una ruta
# montada exclusivamente en `tests/integration/test_client_version_gate.py`.
# ---------------------------------------------------------------------------


async def test_client_below_minimum_version_gets_426_on_the_login_route(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json=_login_body(_unique_username("cliente-viejo"), "cualquier-cosa-larga-9"),
            headers={"X-Melora-Client": "melora-flutter/0.9.0 (android)"},
        )
    await app.state.login_service.aclose()

    assert response.status_code == 426
    assert response.json()["code"] == "client.too_old"


# ---------------------------------------------------------------------------
# §3.3: base de datos no disponible -> 503, nunca 401 (mentiría sobre la
# credencial). Router aislado, sin pasar por `create_app()`/`melora_ci`: lo
# único que hay que demostrar es que `DatabaseUnavailableError` se traduce
# a la respuesta correcta, no ejercitar una base real que sí responde.
# ---------------------------------------------------------------------------


async def test_database_unavailable_returns_503_and_never_a_credential_verdict() -> None:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import create_async_engine

    from melora.identity.login import LoginService
    from melora.identity.passwords import Argon2PasswordHasher, load_password_hashing_settings
    from melora.interfaces.http.routes.auth import build_auth_router

    # Puerto 1: nada escucha ahí, así que la conexión falla rápido y de forma
    # determinista, sin depender de que `melora_ci` esté arriba o abajo.
    unreachable_engine = create_async_engine(
        "postgresql+asyncpg://baduser:badpass@127.0.0.1:1/nodb"
    )
    login_service = LoginService(
        engine=unreachable_engine,
        hasher=Argon2PasswordHasher(load_password_hashing_settings()),
        access_token_ttl_seconds=900,
        refresh_token_settings=_TEST_REFRESH_TOKEN_SETTINGS,
        session_absolute_max_days_remembered=_TEST_SESSION_ABSOLUTE_MAX_DAYS_REMEMBERED,
    )
    app = FastAPI()
    app.include_router(build_auth_router(login_service))

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login", json=_login_body("cualquiera", "cualquier-cosa-larga-9")
        )
    await login_service.aclose()

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert RETRY_AFTER_HEADER in response.headers
    assert response.headers["Cache-Control"] == "no-store"
