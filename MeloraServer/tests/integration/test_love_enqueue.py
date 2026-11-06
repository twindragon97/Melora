"""Encolar loves desde `PUT/DELETE` de like (M22 S11a), contra PostgreSQL real con el rol `app`.

Cubre spec m22 §6 (filas de ruta de like), D-294.1 y L-1/L-2 en lo que toca a encolar.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.seed_playback import enlazar, insertar_asset, insertar_pista, motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_PASSWORD = "correcaminos-azul-42"
_PATH = "/api/v1/me/library/tracks"
_PREFIX = "love-s11a-"
_USER_TABLES = ("lastfm_love_queue", "lastfm_love_sent", "track_like", "lastfm_link")


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def track_id(test_db_env: Settings):
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            track = await insertar_pista(connection)
            asset = await insertar_asset(connection)
            await enlazar(
                connection, track, asset, is_primary=True, bound_at=datetime.now(timezone.utc)
            )
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track}
                )
            ).scalar_one()
        yield track
        async with engine.begin() as connection:
            for table in ("lastfm_love_queue", "lastfm_love_sent", "track_like"):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE track_id = :t"), {"t": track}
                )
            await connection.execute(
                text("DELETE FROM album_track WHERE track_id = :t"), {"t": track}
            )
            await connection.execute(
                text("DELETE FROM album WHERE primary_artist_id = :a"), {"a": artist}
            )
            await connection.execute(text("DELETE FROM track_asset WHERE track_id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM audio_asset WHERE id = :a"), {"a": asset})
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})
    finally:
        await engine.dispose()


@pytest.fixture
async def created_users(test_db_env: Settings):
    users: list[uuid.UUID] = []
    yield users
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            for user_id in users:
                for table in _USER_TABLES:
                    await connection.execute(
                        text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id}
                    )
    finally:
        await engine.dispose()


def _client() -> httpx.AsyncClient:
    app = create_app(catalog_provider_factory=lambda: None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _login(settings: Settings, client: httpx.AsyncClient, users: list[uuid.UUID]):
    nombre = f"{_PREFIX}{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    users.append(user_id)
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _run(settings: Settings, sql: str, **params):
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params)
            return result.mappings().all() if result.returns_rows else None
    finally:
        await engine.dispose()


async def _link(settings: Settings, user_id: uuid.UUID, *, status: str = "linked") -> None:
    await _run(
        settings,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
        "session_key_ciphertext, session_key_key_version, status, linked_at) "
        "VALUES (:u, :n, :n, :sk, 1, :status, :at)",
        u=user_id,
        n=f"lfm{uuid.uuid4().hex[:8]}",
        sk=b"cifrado-de-prueba",
        status=status,
        at=datetime.now(timezone.utc) - timedelta(days=3),
    )


async def _seed_sent(settings: Settings, user_id: uuid.UUID, track: uuid.UUID) -> None:
    await _run(
        settings,
        "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
        "VALUES (:u, :t, 'A', 'T', now())",
        u=user_id,
        t=track,
    )


async def _queue(settings: Settings, user_id: uuid.UUID):
    return await _run(
        settings,
        "SELECT track_id, action, artist, track, state, attempts, claimed_at, version "
        "FROM lastfm_love_queue WHERE user_id = :u",
        u=user_id,
    )


async def _likes(settings: Settings, user_id: uuid.UUID) -> int:
    rows = await _run(
        settings, "SELECT count(*) AS n FROM track_like WHERE user_id = :u", u=user_id
    )
    return rows[0]["n"]


async def _put(client, headers, track):
    response = await client.put(_PATH, params={"id": str(track)}, headers=headers)
    assert response.status_code == 200, response.text
    return response


async def _delete(client, headers, track):
    response = await client.delete(_PATH, params={"id": str(track)}, headers=headers)
    assert response.status_code == 204, response.text


async def test_like_encola_love_con_los_nombres_actuales(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user)
        await _put(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    names = (
        await _run(
            test_db_env,
            "SELECT t.title, ar.name AS artist FROM track t "
            "JOIN artist ar ON ar.id = t.primary_artist_id WHERE t.id = :t",
            t=track_id,
        )
    )[0]
    assert (row["action"], row["state"], row["attempts"], row["version"]) == ("love", "pending", 0, 1)
    assert (row["artist"], row["track"]) == (names["artist"], names["title"])
    assert row["claimed_at"] is None


async def test_put_repetido_no_encola_otra_vez(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user)
        await _put(client, headers, track_id)
        await _put(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    assert row["version"] == 1


async def test_unlike_sin_sent_ni_cola_no_encola(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    # Like anterior a vincular (D-294.1): el like existe, pero Last.fm nunca lo supo.
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _put(client, headers, track_id)
        await _link(test_db_env, user)
        await _delete(client, headers, track_id)

    assert await _queue(test_db_env, user) == []
    assert await _likes(test_db_env, user) == 0


async def test_unlike_con_sent_encola_unlove_sin_nombres(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _put(client, headers, track_id)
        await _link(test_db_env, user)
        await _seed_sent(test_db_env, user, track_id)
        await _delete(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    assert (row["action"], row["artist"], row["track"], row["state"]) == (
        "unlove",
        None,
        None,
        "pending",
    )


async def test_like_y_unlike_seguidos_dejan_una_fila_unlove_con_version_subida(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user)
        await _put(client, headers, track_id)
        await _delete(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    assert (row["action"], row["version"], row["attempts"], row["claimed_at"]) == (
        "unlove",
        2,
        0,
        None,
    )
    assert (row["artist"], row["track"]) == (None, None)


async def test_upsert_reinicia_un_intento_en_curso(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    # Una fila `sending` con intentos: el like nuevo la deja `pending`, sin reclamar y a cero.
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user)
        await _put(client, headers, track_id)
        await _run(
            test_db_env,
            "UPDATE lastfm_love_queue SET state = 'sending', claimed_at = now(), attempts = 3 "
            "WHERE user_id = :u",
            u=user,
        )
        await _delete(client, headers, track_id)
        await _put(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    assert (row["action"], row["state"], row["attempts"], row["claimed_at"], row["version"]) == (
        "love",
        "pending",
        0,
        None,
        3,
    )


async def test_sin_vinculo_no_encola(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _put(client, headers, track_id)
        await _seed_sent(test_db_env, user, track_id)
        await _delete(client, headers, track_id)

    assert await _queue(test_db_env, user) == []


async def test_auth_error_tambien_encola(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user, status="auth_error")
        await _put(client, headers, track_id)

    (row,) = await _queue(test_db_env, user)
    assert row["action"] == "love"


async def test_aislamiento_entre_usuarios(
    test_db_env: Settings, track_id: uuid.UUID, created_users: list[uuid.UUID]
) -> None:
    async with _client() as client:
        linked, linked_headers = await _login(test_db_env, client, created_users)
        unlinked, unlinked_headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, linked)
        await _put(client, linked_headers, track_id)
        await _put(client, unlinked_headers, track_id)
        # El unlike del usuario sin rastro no toca la fila del otro.
        await _delete(client, unlinked_headers, track_id)

    (row,) = await _queue(test_db_env, linked)
    assert (row["action"], row["version"]) == ("love", 1)
    assert await _queue(test_db_env, unlinked) == []


async def test_un_fallo_del_encolado_revierte_el_like(
    test_db_env: Settings,
    track_id: uuid.UUID,
    created_users: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from melora.interfaces.http.routes import library as library_routes

    async def broken(connection, user_id, track):
        raise RuntimeError("fallo simulado del encolado")

    monkeypatch.setattr(library_routes, "enqueue_love", broken)
    async with _client() as client:
        user, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user)
        try:
            response = await client.put(_PATH, params={"id": str(track_id)}, headers=headers)
            assert response.status_code >= 500
        except RuntimeError:
            pass

    assert await _likes(test_db_env, user) == 0
    assert await _queue(test_db_env, user) == []
