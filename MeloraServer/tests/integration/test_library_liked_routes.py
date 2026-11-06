"""`GET /me/library/tracks` y `contains` (M10 S6) contra PostgreSQL real.

Prueba corta de S6: una pista likeada que dejó de ser visible **sigue** en Liked
(`m10-saves.md` §2.2.2). El resto de la integración del milestone es T1.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.interfaces.http.listen_visibility import is_track_visible_to_user
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.seed_playback import insertar_pista, motor_propietario

_PASSWORD = "correcaminos-azul-42"
_LIKED = "/api/v1/me/library/tracks"
_CONTAINS = _LIKED + "/contains"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _login(settings: Settings, client: httpx.AsyncClient):
    nombre = f"liked-s6-{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(
            username=nombre, email=f"{nombre}@example.test", password=_PASSWORD, role=Role.LISTENER
        ),
        TEST_KEYRING,
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_pista_likeada_que_no_es_visible_sigue_en_la_pagina_y_en_contains(
    test_db_env: Settings,
) -> None:
    engine = motor_propietario(test_db_env)
    app = create_app(catalog_provider_factory=lambda: None)
    track_id: uuid.UUID | None = None
    artist_id: uuid.UUID | None = None
    try:
        async with engine.begin() as connection:
            track_id = await insertar_pista(connection)
            artist_id = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
                )
            ).scalar_one()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            user_id, headers = await _login(test_db_env, client)
            async with engine.begin() as connection:
                # Sin audio, sin álbum, sin escuchas: D-150 no la deja ver al usuario.
                assert not await is_track_visible_to_user(connection, user_id, track_id)
                await connection.execute(
                    text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
                    {"u": user_id, "t": track_id},
                )
            page = await client.get(_LIKED, headers=headers)
            missing = uuid.uuid4()
            contains = await client.get(
                _CONTAINS, params={"ids": f"{track_id},{missing}"}, headers=headers
            )
            again = await client.put(_LIKED, params={"id": str(track_id)}, headers=headers)
            other_id, other = await _login(test_db_env, client)
            other_page = await client.get(_LIKED, headers=other)
            other_contains = await client.get(
                _CONTAINS, params={"ids": str(track_id)}, headers=other
            )

        assert page.status_code == 200
        body = page.json()
        assert [item["row"]["item_id"] for item in body["items"]] == [f"liked-{track_id}"]
        row = body["items"][0]["row"]
        assert row["track"]["id"] == str(track_id)
        assert row["user_state"]["is_liked"] is True
        assert row["user_state"]["added_at"] == body["items"][0]["added_at"]
        assert body["next_cursor"] is None
        assert contains.json() == {"liked": {str(track_id): True, str(missing): False}}
        # `PUT` sobre un like que ya existe y dejó de verse: 200 con la fecha original (S5).
        assert again.status_code == 200
        assert again.json()["liked_at"] == body["items"][0]["added_at"]
        # Aislamiento: otro usuario no ve ese like.
        assert other_page.json()["items"] == []
        assert other_contains.json() == {"liked": {str(track_id): False}}
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM track_like WHERE track_id = :t"), {"t": track_id}
            )
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await engine.dispose()
