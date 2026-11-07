"""`require_session` (M4 §3.2): los seis rechazos, y la deuda 1 de M3.

Contra `melora_ci`, sobre la app ASGI real (`httpx.ASGITransport`), igual que
`test_login.py`. Las filas de `app_user`/`session` se insertan directamente
con SQL (rol `melora_owner`) para poder fijar con precisión cada campo que
decide un rechazo concreto, en vez de depender de un login real y de esperar
a que un token caduque.

Se monta una única ruta de prueba, protegida con `Depends(require_session)`,
sobre la app real que construye `create_app()`: esa app ya trae
`app.state.session_validator` resuelto (`interfaces/http/app.py`), así que la
ruta de prueba usa exactamente el mismo validador que usaría una ruta de
producción.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.interfaces.http.app import create_app
from melora.interfaces.http.authentication import require_session
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_PROTECTED_PATH = "/api/v1/_test/protected"

_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', :status, :now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, "
    "absolute_expires_at, revoked_at) "
    "VALUES (:id, :user_id, :access_token_hash, :access_token_expires_at, "
    "'Test device', 'unknown', false, :created_at, :last_seen_at, :expires_at, "
    "'2999-01-01T00:00:00Z', :revoked_at)"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _build_app(test_db_env: Settings):
    """La app real, más una única ruta protegida de prueba."""
    app = create_app(settings=test_db_env)
    router = APIRouter()

    @router.get(_PROTECTED_PATH)
    async def _protected(session=Depends(require_session)) -> dict[str, str]:
        return {"user_id": str(session.user_id)}

    app.include_router(router)
    return app


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _insert_user_and_session(
    settings: Settings,
    *,
    account_status: str = "active",
    access_token_expires_in: timedelta = timedelta(seconds=900),
    session_expires_in: timedelta = timedelta(hours=24),
    revoked_at: datetime | None = None,
    last_seen_at: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Inserta un `app_user`/`session` con los campos exactos que decide un
    rechazo concreto de §3.2, y devuelve el access token en claro.
    """
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    username = f"user-{uuid.uuid4().hex[:12]}"
    access_token = generate_access_token()
    now = datetime.now(timezone.utc)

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
                        "status": account_status,
                        "now": now,
                    },
                )
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": hash_access_token(access_token),
                        "access_token_expires_at": now + access_token_expires_in,
                        "created_at": now,
                        "last_seen_at": last_seen_at or now,
                        "expires_at": now + session_expires_in,
                        "revoked_at": revoked_at,
                    },
                )
    finally:
        await engine.dispose()
    return user_id, session_id, access_token


async def _fetch_last_seen_at(settings: Settings, session_id: uuid.UUID) -> datetime:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text("SELECT last_seen_at FROM session WHERE id = :id"), {"id": session_id}
            )
    finally:
        await engine.dispose()


async def _set_account_status(settings: Settings, user_id: uuid.UUID, status: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("UPDATE app_user SET status = :status WHERE id = :id"),
                    {"status": status, "id": user_id},
                )
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Camino feliz.
# ---------------------------------------------------------------------------


async def test_a_valid_session_grants_access(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)
    _, _, access_token = await _insert_user_and_session(test_db_env)

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Los seis rechazos de §3.2, en el orden de la especificación.
# ---------------------------------------------------------------------------


async def test_missing_authorization_header_is_token_missing(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)

    async with _client(app) as client:
        response = await client.get(_PROTECTED_PATH)
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_missing"


async def test_malformed_authorization_header_is_token_missing(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)

    async with _client(app) as client:
        response = await client.get(_PROTECTED_PATH, headers={"Authorization": "Token abc123"})
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_missing"


async def test_an_unknown_token_is_token_invalid(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)
    unknown_token = generate_access_token()

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {unknown_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_invalid"


async def test_an_expired_access_token_is_token_expired(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)
    _, _, access_token = await _insert_user_and_session(
        test_db_env, access_token_expires_in=timedelta(seconds=-1)
    )

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_expired"


async def test_a_revoked_session_is_session_revoked(test_db_env: Settings) -> None:
    app = _build_app(test_db_env)
    _, _, access_token = await _insert_user_and_session(
        test_db_env, revoked_at=datetime.now(timezone.utc)
    )

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"


async def test_a_session_past_its_overall_expiry_is_session_revoked(
    test_db_env: Settings,
) -> None:
    """`session.expires_at` ya pasado, aunque el access token siga sin caducar
    y `revoked_at` sea `NULL`: la sesión entera, no solo el token corto, es
    lo que decide (M4 §2.1).
    """
    app = _build_app(test_db_env)
    _, _, access_token = await _insert_user_and_session(
        test_db_env, session_expires_in=timedelta(seconds=-1)
    )

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"


# ---------------------------------------------------------------------------
# Deuda 1 (M3 -> M4 §3.2): lo primero que el encargo pide ver funcionando.
# ---------------------------------------------------------------------------


async def test_disabling_the_account_after_issuing_the_session_ends_it(
    test_db_env: Settings,
) -> None:
    """Verificado en M3 (hallazgo informativo 4 de la auditoría de seguridad,
    m3-login §8.6 punto 15): emitir sesión, desactivar la cuenta, y la
    siguiente petición autenticada debe dar `401` -- sin esto, la sesión
    seguiría valiendo hasta que su access token caducara solo.
    """
    app = _build_app(test_db_env)
    user_id, _, access_token = await _insert_user_and_session(test_db_env)

    async with _client(app) as client:
        before_disabling = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
        await _set_account_status(test_db_env, user_id, "disabled")
        after_disabling = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert before_disabling.status_code == 200
    assert after_disabling.status_code == 401
    assert after_disabling.json()["code"] == "auth.account_disabled"


# ---------------------------------------------------------------------------
# `last_seen_at` con estrangulamiento (§3.4).
# ---------------------------------------------------------------------------


async def test_last_seen_at_is_not_updated_within_the_throttle_window(
    test_db_env: Settings,
) -> None:
    app = _build_app(test_db_env)
    _, session_id, access_token = await _insert_user_and_session(test_db_env)
    last_seen_before = await _fetch_last_seen_at(test_db_env, session_id)

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 200
    last_seen_after = await _fetch_last_seen_at(test_db_env, session_id)
    assert last_seen_after == last_seen_before


async def test_last_seen_at_updates_once_the_throttle_window_has_passed(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Con el estrangulamiento a `0`, toda petición autenticada actualiza
    `last_seen_at`: demuestra que la escritura de §3.4 ocurre de verdad, no
    solo que la ausencia de escritura (la prueba de arriba) no rompe nada.
    """
    monkeypatch.setenv("MELORA_SESSION_LAST_SEEN_THROTTLE_SECONDS", "0")
    app = _build_app(test_db_env)
    _, session_id, access_token = await _insert_user_and_session(
        test_db_env, last_seen_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    last_seen_before = await _fetch_last_seen_at(test_db_env, session_id)

    async with _client(app) as client:
        response = await client.get(
            _PROTECTED_PATH, headers={"Authorization": f"Bearer {access_token}"}
        )
    await app.state.login_service.aclose()

    assert response.status_code == 200
    last_seen_after = await _fetch_last_seen_at(test_db_env, session_id)
    assert last_seen_after > last_seen_before
