"""Los cuatro endpoints de sesiones y logout (M4 §6-7.5, paso 5 de
`docs/specifications/m4-sessions.md` §9).

Contra `melora_ci`, sobre la app ASGI real (`httpx.ASGITransport`), mismo
estilo que `test_refresh.py` y `test_session_validation.py`: las filas de
`app_user`/`session`/`refresh_token` se insertan directamente con SQL (rol
`melora_owner`) para poder fijar con precisión el estado de cada escenario.

Esta suite demuestra, en este orden, los cuatro requisitos explícitos del
encargo:

1. Cerrar sesión cierra de verdad: revoca el access token **y** el refresh
   token de la misma familia (§6.1).
2. La lista de sesiones no filtra nada de otro usuario (§7.4).
3. `revoke_sessions_for_user` funciona y queda probada aunque hoy no tenga
   llamador de producción para `account_disabled` (§6.4).
4. "Cerrar esta", "cerrar las demás" y "cerrar todas" hacen exactamente lo
   que dicen, ni más ni menos (§6.2, §7.5).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.refresh import build_refresh_token, generate_refresh_secret, hash_refresh_token
from melora.identity.sessions import revoke_sessions_for_user
from melora.interfaces.http.app import create_app
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_LOGOUT_PATH = "/api/v1/auth/logout"
_SESSIONS_PATH = "/api/v1/me/sessions"
_REFRESH_PATH = "/api/v1/auth/refresh"


def _revoke_path(session_id: uuid.UUID) -> str:
    return f"/api/v1/me/sessions/{session_id}"


_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', 'active', :now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, "
    "absolute_expires_at, revoked_at, revoke_reason) "
    "VALUES (:id, :user_id, :access_token_hash, :access_token_expires_at, "
    ":device_name, :platform, :remember_device, :now, :last_seen_at, :expires_at, "
    "'2999-01-01T00:00:00Z', :revoked_at, :revoke_reason)"
)

_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token "
    "(id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', :now, :expires_at)"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _insert_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    username = f"user-{uuid.uuid4().hex[:12]}"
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
                        "now": now,
                    },
                )
    finally:
        await engine.dispose()
    return user_id


async def _insert_session(
    settings: Settings,
    user_id: uuid.UUID,
    *,
    device_name: str = "Test device",
    platform: str = "unknown",
    remember_device: bool = False,
    last_seen_at: datetime | None = None,
    session_expires_in: timedelta = timedelta(hours=24),
    revoked_at: datetime | None = None,
    revoke_reason: str | None = None,
) -> tuple[uuid.UUID, str]:
    session_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    access_token = generate_access_token()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": hash_access_token(access_token),
                        "access_token_expires_at": now + timedelta(seconds=900),
                        "device_name": device_name,
                        "platform": platform,
                        "remember_device": remember_device,
                        "now": now,
                        "last_seen_at": last_seen_at or now,
                        "expires_at": now + session_expires_in,
                        "revoked_at": revoked_at,
                        "revoke_reason": revoke_reason,
                    },
                )
    finally:
        await engine.dispose()
    return session_id, access_token


async def _insert_refresh_token(
    settings: Settings, session_id: uuid.UUID, *, expires_in: timedelta = timedelta(days=90)
) -> str:
    plain_token = build_refresh_token(session_id, generate_refresh_secret())
    now = datetime.now(timezone.utc)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    {
                        "id": uuid.uuid4(),
                        "session_id": session_id,
                        "token_hash": hash_refresh_token(plain_token),
                        "now": now,
                        "expires_at": now + expires_in,
                    },
                )
    finally:
        await engine.dispose()
    return plain_token


async def _fetch_session(settings: Settings, session_id: uuid.UUID) -> dict:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT revoked_at, revoke_reason FROM session WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            ).mappings().first()
    finally:
        await engine.dispose()
    assert row is not None
    return dict(row)


async def _fetch_refresh_token_status(settings: Settings, plain_token: str) -> str:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            status = await connection.scalar(
                text("SELECT status FROM refresh_token WHERE token_hash = :hash"),
                {"hash": hash_refresh_token(plain_token)},
            )
    finally:
        await engine.dispose()
    assert status is not None
    return status


def _auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


# ---------------------------------------------------------------------------
# Requisito 1: cerrar sesión cierra de verdad -- los dos lados, access y
# refresh (§6.1). Sin la segunda escritura, el refresh sobreviviría al
# logout y "cerrar sesión" sería decorativo.
# ---------------------------------------------------------------------------


async def test_logout_revokes_both_the_access_token_and_the_refresh_family(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    session_id, access_token = await _insert_session(test_db_env, user_id)
    refresh_token = await _insert_refresh_token(test_db_env, session_id)

    async with _client(app) as client:
        logout_response = await client.post(_LOGOUT_PATH, headers=_auth_headers(access_token))
        assert logout_response.status_code == 204

        # Lado 1: el access token ya no autentica.
        list_response = await client.get(_SESSIONS_PATH, headers=_auth_headers(access_token))
        assert list_response.status_code == 401
        assert list_response.json()["code"] == "auth.session_revoked"

        # Lado 2, el que un logout "decorativo" dejaría vivo: el refresh
        # token de la misma familia tampoco produce un par nuevo.
        refresh_response = await client.post(_REFRESH_PATH, json={"refresh_token": refresh_token})
    assert refresh_response.status_code == 401
    assert refresh_response.json()["code"] == "auth.session_revoked"

    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is not None
    assert session_row["revoke_reason"] == "user_logout"
    assert await _fetch_refresh_token_status(test_db_env, refresh_token) == "revoked"


async def test_logout_is_idempotent_and_does_not_touch_other_sessions(
    test_db_env: Settings,
) -> None:
    """Logout repetido no es un error, y no revoca nada más que la sesión propia."""
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    session_id, access_token = await _insert_session(test_db_env, user_id)
    other_session_id, other_access_token = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        first = await client.post(_LOGOUT_PATH, headers=_auth_headers(access_token))
        assert first.status_code == 204

        still_alive = await client.get(_SESSIONS_PATH, headers=_auth_headers(other_access_token))
    assert still_alive.status_code == 200

    other_row = await _fetch_session(test_db_env, other_session_id)
    assert other_row["revoked_at"] is None


# ---------------------------------------------------------------------------
# Requisito 2: la lista de sesiones no filtra nada de otro usuario (§7.4).
# ---------------------------------------------------------------------------


async def test_list_sessions_never_leaks_another_users_sessions(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_a = await _insert_user(test_db_env)
    user_b = await _insert_user(test_db_env)
    session_a, token_a = await _insert_session(
        test_db_env, user_a, device_name="Pixel 7", platform="android"
    )
    await _insert_session(test_db_env, user_b, device_name="Pixel 7", platform="android")

    async with _client(app) as client:
        response = await client.get(_SESSIONS_PATH, headers=_auth_headers(token_a))

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"items"}
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["id"] == str(session_a)
    assert item["is_current"] is True
    # `device_name`/`platform` son lo que dijo el cliente, no una identidad:
    # coinciden con los de la sesión de otro usuario y eso no es un fallo.
    assert item["device_name"] == "Pixel 7"
    assert item["platform"] == "android"
    assert set(item.keys()) == {
        "id", "device_name", "platform", "created_at", "last_seen_at",
        "remember_device", "is_current",
    }
    # No hay ip/location/user_agent ni nada derivado (D-28).
    assert "ip" not in item and "user_agent" not in item and "location" not in item


async def test_list_sessions_excludes_revoked_and_shows_multiple_alive_sessions(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    current_id, current_token = await _insert_session(test_db_env, user_id)
    other_id, _ = await _insert_session(test_db_env, user_id)
    await _insert_session(
        test_db_env,
        user_id,
        revoked_at=datetime.now(timezone.utc),
        revoke_reason="user_logout",
    )

    async with _client(app) as client:
        response = await client.get(_SESSIONS_PATH, headers=_auth_headers(current_token))

    assert response.status_code == 200
    ids = {item["id"] for item in response.json()["items"]}
    assert ids == {str(current_id), str(other_id)}


# ---------------------------------------------------------------------------
# Requisito 3: `revoke_sessions_for_user` (§6.4). Sin llamador de producción
# para `account_disabled` todavía, pero probada directamente: es la función
# que M24a enganchará.
# ---------------------------------------------------------------------------


async def test_revoke_sessions_for_user_revokes_every_alive_session_and_its_refresh_tokens(
    test_db_env: Settings,
) -> None:
    user_id = await _insert_user(test_db_env)
    session_one, _ = await _insert_session(test_db_env, user_id)
    session_two, _ = await _insert_session(test_db_env, user_id)
    refresh_one = await _insert_refresh_token(test_db_env, session_one)
    refresh_two = await _insert_refresh_token(test_db_env, session_two)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        revoked_count = await revoke_sessions_for_user(engine, user_id, "account_disabled")
    finally:
        await engine.dispose()

    assert revoked_count == 2
    for session_id in (session_one, session_two):
        row = await _fetch_session(test_db_env, session_id)
        assert row["revoked_at"] is not None
        assert row["revoke_reason"] == "account_disabled"
    assert await _fetch_refresh_token_status(test_db_env, refresh_one) == "revoked"
    assert await _fetch_refresh_token_status(test_db_env, refresh_two) == "revoked"


async def test_revoke_sessions_for_user_is_idempotent(test_db_env: Settings) -> None:
    user_id = await _insert_user(test_db_env)
    await _insert_session(test_db_env, user_id)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        first = await revoke_sessions_for_user(engine, user_id, "account_disabled")
        second = await revoke_sessions_for_user(engine, user_id, "account_disabled")
    finally:
        await engine.dispose()

    assert first == 1
    assert second == 0


async def test_revoke_sessions_for_user_can_exclude_one_session(test_db_env: Settings) -> None:
    user_id = await _insert_user(test_db_env)
    kept_id, _ = await _insert_session(test_db_env, user_id)
    revoked_id, _ = await _insert_session(test_db_env, user_id)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        revoked_count = await revoke_sessions_for_user(
            engine, user_id, "user_revoked_others", except_session_id=kept_id
        )
    finally:
        await engine.dispose()

    assert revoked_count == 1
    kept_row = await _fetch_session(test_db_env, kept_id)
    revoked_row = await _fetch_session(test_db_env, revoked_id)
    assert kept_row["revoked_at"] is None
    assert revoked_row["revoked_at"] is not None


async def test_revoke_sessions_for_user_never_touches_another_users_sessions(
    test_db_env: Settings,
) -> None:
    user_a = await _insert_user(test_db_env)
    user_b = await _insert_user(test_db_env)
    session_b, _ = await _insert_session(test_db_env, user_b)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        revoked_count = await revoke_sessions_for_user(engine, user_a, "account_disabled")
    finally:
        await engine.dispose()

    assert revoked_count == 0
    row = await _fetch_session(test_db_env, session_b)
    assert row["revoked_at"] is None


# ---------------------------------------------------------------------------
# Requisito 4: "cerrar esta" (ya cubierto arriba), "cerrar las demás" y
# "cerrar todas" hacen exactamente lo que dicen (§6.2, §7.5).
# ---------------------------------------------------------------------------


async def test_revoke_scope_others_does_not_evict_the_requester(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    current_id, current_token = await _insert_session(test_db_env, user_id)
    other_id, other_token = await _insert_session(test_db_env, user_id)
    other_refresh = await _insert_refresh_token(test_db_env, other_id)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/me/sessions/revoke",
            json={"scope": "others"},
            headers=_auth_headers(current_token),
        )
        assert response.status_code == 200
        assert response.json() == {"revoked_count": 1}

        # El que pidió "cerrar las demás" sigue dentro.
        still_in = await client.get(_SESSIONS_PATH, headers=_auth_headers(current_token))
        assert still_in.status_code == 200
        assert [item["id"] for item in still_in.json()["items"]] == [str(current_id)]

        # La otra sesión sí murió, por los dos lados.
        evicted = await client.get(_SESSIONS_PATH, headers=_auth_headers(other_token))
    assert evicted.status_code == 401
    assert await _fetch_refresh_token_status(test_db_env, other_refresh) == "revoked"

    other_row = await _fetch_session(test_db_env, other_id)
    assert other_row["revoke_reason"] == "user_revoked_others"

    # Idempotente: repetir la llamada no encuentra nada más que revocar.
    async with _client(app) as client:
        repeat = await client.post(
            "/api/v1/me/sessions/revoke",
            json={"scope": "others"},
            headers=_auth_headers(current_token),
        )
    assert repeat.status_code == 200
    assert repeat.json() == {"revoked_count": 0}


async def test_revoke_scope_all_evicts_the_requester_too(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    current_id, current_token = await _insert_session(test_db_env, user_id)
    other_id, _ = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/me/sessions/revoke",
            json={"scope": "all"},
            headers=_auth_headers(current_token),
        )
        assert response.status_code == 200
        assert response.json() == {"revoked_count": 2}

        # El propio solicitante queda fuera desde la siguiente petición.
        after = await client.get(_SESSIONS_PATH, headers=_auth_headers(current_token))
    assert after.status_code == 401
    assert after.json()["code"] == "auth.session_revoked"

    for session_id in (current_id, other_id):
        row = await _fetch_session(test_db_env, session_id)
        assert row["revoked_at"] is not None
        assert row["revoke_reason"] == "user_revoked_all"


async def test_revoke_scope_rejects_an_unknown_scope(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, token = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        response = await client.post(
            "/api/v1/me/sessions/revoke", json={"scope": "everything"}, headers=_auth_headers(token)
        )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


# ---------------------------------------------------------------------------
# `DELETE /me/sessions/{id}` (§7.5): una sesión concreta, sin filtrar
# existencia de la ajena (ADR-0011 §2).
# ---------------------------------------------------------------------------


async def test_delete_one_session_revokes_it_and_its_refresh_family(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, current_token = await _insert_session(test_db_env, user_id)
    target_id, target_token = await _insert_session(test_db_env, user_id)
    target_refresh = await _insert_refresh_token(test_db_env, target_id)

    async with _client(app) as client:
        response = await client.delete(_revoke_path(target_id), headers=_auth_headers(current_token))
        assert response.status_code == 204

        evicted = await client.get(_SESSIONS_PATH, headers=_auth_headers(target_token))
    assert evicted.status_code == 401
    assert await _fetch_refresh_token_status(test_db_env, target_refresh) == "revoked"

    row = await _fetch_session(test_db_env, target_id)
    assert row["revoke_reason"] == "user_revoked"


async def test_delete_session_is_idempotent_for_an_already_revoked_own_session(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, current_token = await _insert_session(test_db_env, user_id)
    target_id, _ = await _insert_session(
        test_db_env,
        user_id,
        revoked_at=datetime.now(timezone.utc),
        revoke_reason="user_logout",
    )

    async with _client(app) as client:
        response = await client.delete(_revoke_path(target_id), headers=_auth_headers(current_token))

    assert response.status_code == 204


async def test_delete_session_of_another_user_is_not_found_not_forbidden(
    test_db_env: Settings,
) -> None:
    """Aislamiento entre usuarios (invariante del proyecto): un usuario no
    puede revocar la sesión de otro ni enterarse de que existe -- ADR-0011
    §2 exige el mismo `404` que un identificador inexistente.
    """
    app = create_app(settings=test_db_env)
    user_a = await _insert_user(test_db_env)
    user_b = await _insert_user(test_db_env)
    _, token_a = await _insert_session(test_db_env, user_a)
    session_b, token_b = await _insert_session(test_db_env, user_b)

    async with _client(app) as client:
        response = await client.delete(_revoke_path(session_b), headers=_auth_headers(token_a))
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

        # La sesión de B, intacta: A nunca pudo tocarla.
        still_alive = await client.get(_SESSIONS_PATH, headers=_auth_headers(token_b))
    assert still_alive.status_code == 200


async def test_delete_unknown_session_id_is_not_found(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, token = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        response = await client.delete(_revoke_path(uuid.uuid4()), headers=_auth_headers(token))

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_delete_session_with_a_malformed_id_is_a_validation_error(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, token = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        response = await client.delete(
            "/api/v1/me/sessions/not-a-uuid", headers=_auth_headers(token)
        )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


# ---------------------------------------------------------------------------
# Rechazos comunes: sin sesión, y límite de peticiones (§7.5: 30/min por
# usuario en las dos operaciones de revocación).
# ---------------------------------------------------------------------------


async def test_all_four_endpoints_require_a_session(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        logout_response = await client.post(_LOGOUT_PATH)
        list_response = await client.get(_SESSIONS_PATH)
        delete_response = await client.delete(_revoke_path(uuid.uuid4()))
        revoke_response = await client.post(
            "/api/v1/me/sessions/revoke", json={"scope": "all"}
        )

    for response in (logout_response, list_response, delete_response, revoke_response):
        assert response.status_code == 401
        assert response.json()["code"] == "auth.token_missing"


async def test_session_mutation_rate_limit_blocks_past_thirty_per_minute(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.interfaces.http import refresh_session_rate_limit as limiter_module

    monkeypatch.setattr(limiter_module.time, "monotonic", lambda: 1_000.0)
    app = create_app(settings=test_db_env)
    user_id = await _insert_user(test_db_env)
    _, token = await _insert_session(test_db_env, user_id)

    async with _client(app) as client:
        responses = [
            await client.post(
                "/api/v1/me/sessions/revoke",
                json={"scope": "others"},
                headers=_auth_headers(token),
            )
            for _ in range(31)
        ]

    assert [r.status_code for r in responses[:30]] == [200] * 30
    blocked = responses[30]
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    assert RETRY_AFTER_HEADER in blocked.headers


# ---------------------------------------------------------------------------
# Base de datos no disponible (§7.3-§7.5): `503`, nunca un veredicto sobre la
# sesión.
# ---------------------------------------------------------------------------


async def test_database_unavailable_returns_503_for_logout() -> None:
    from fastapi import FastAPI

    from melora.identity.sessions import SessionService
    from melora.interfaces.http.authentication import require_session
    from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
    from melora.interfaces.http.routes.sessions import build_sessions_router

    unreachable_engine = create_async_engine(
        "postgresql+asyncpg://baduser:badpass@127.0.0.1:1/nodb"
    )
    session_service = SessionService(engine=unreachable_engine)
    app = FastAPI()
    app.include_router(build_sessions_router(session_service, RefreshSessionRateLimiter()))

    async def _fake_session() -> object:
        from melora.identity.session_validation import AuthenticatedSession

        return AuthenticatedSession(
            user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
        )

    app.dependency_overrides[require_session] = _fake_session

    async with _client(app) as client:
        response = await client.post(_LOGOUT_PATH)
    await session_service.aclose()

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert RETRY_AFTER_HEADER in response.headers


async def test_non_ascii_bearer_token_is_rejected_not_a_server_error(
    test_db_env: Settings,
) -> None:
    """La otra mitad del mismo defecto, y la de superficie más ancha.

    El access token sale de la cabecera `Authorization`, que el servidor ASGI
    decodifica como latin-1: cualquier byte alto llegaba al hasheo como
    carácter no ASCII y tumbaba **cualquier** endpoint autenticado, no solo el
    refresh. Reproducido contra el servidor real durante la revisión de M4.
    """
    app = create_app(settings=test_db_env)

    # Bytes crudos, no una cadena: `httpx` se niega a codificar una cabecera
    # no ASCII desde texto, pero por el cable viaja un byte alto sin más, y el
    # servidor ASGI lo decodifica como latin-1. Mandar la cadena habría hecho
    # fallar la prueba en el cliente sin llegar a tocar el servidor, que es
    # justo lo contrario de lo que se quiere comprobar.
    async with _client(app) as client:
        response = await client.get(
            _SESSIONS_PATH,
            headers={b"Authorization": "Bearer ñabc".encode("latin-1")},
        )

    assert response.status_code == 401
    assert response.json()["code"].startswith("auth.")
