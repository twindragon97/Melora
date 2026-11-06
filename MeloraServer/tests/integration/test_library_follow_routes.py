"""`PUT /me/library/artists` (M10 S9) contra PostgreSQL real.

Prueba corta de S9: seguir un artista oculto responde **igual** que uno
inexistente (`m10-saves.md` §2.2.3, D-193). El resto de la integración del
milestone es T2.
"""

from __future__ import annotations

import uuid
from datetime import UTC

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.seed_playback import insertar_pista, motor_propietario

_PASSWORD = "correcaminos-azul-42"
_ARTISTS = "/api/v1/me/library/artists"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _login(settings: Settings, client: httpx.AsyncClient):
    nombre = f"follow-s9-{uuid.uuid4().hex[:10]}"
    await create_user(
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
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, nombre


def _without_request_id(body: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in body.items() if key != "request_id"}


async def test_seguir_un_artista_oculto_da_el_mismo_404_que_uno_inexistente(
    test_db_env: Settings,
) -> None:
    engine = motor_propietario(test_db_env)
    app = create_app(catalog_provider_factory=lambda: None)
    track_id: uuid.UUID | None = None
    artist_id: uuid.UUID | None = None
    try:
        async with engine.begin() as connection:
            # Artista con una pista sin audio y sin álbum: `artist_visible_sql` lo oculta.
            track_id = await insertar_pista(connection)
            artist_id = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
                )
            ).scalar_one()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            headers, _ = await _login(test_db_env, client)
            hidden = await client.put(_ARTISTS, params={"id": str(artist_id)}, headers=headers)
            missing = await client.put(_ARTISTS, params={"id": str(uuid.uuid4())}, headers=headers)
            listed = await client.get(_ARTISTS, headers=headers)

        assert hidden.status_code == missing.status_code == 404
        assert hidden.json()["code"] == "library.artist_not_found"
        assert _without_request_id(hidden.json()) == _without_request_id(missing.json())
        assert listed.json()["items"] == []
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM followed_artist WHERE artist_id = :a"), {"a": artist_id}
            )
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await engine.dispose()


async def test_volver_a_seguir_a_un_artista_que_ya_sigues_y_dejo_de_verse_da_200_con_la_fecha_original(
    test_db_env: Settings,
) -> None:
    engine = motor_propietario(test_db_env)
    app = create_app(catalog_provider_factory=lambda: None)
    track_id: uuid.UUID | None = None
    artist_id: uuid.UUID | None = None
    try:
        async with engine.begin() as connection:
            # Mismo artista oculto de arriba (pista sin audio y sin álbum).
            track_id = await insertar_pista(connection)
            artist_id = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
                )
            ).scalar_one()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            headers, username = await _login(test_db_env, client)
            async with engine.begin() as connection:
                # Lo siguió cuando aún se veía; hoy está oculto. Sólo el dueño de la base
                # puede dejar el estado así: la API ya no lo permitiría.
                original = (
                    await connection.execute(
                        text(
                            "INSERT INTO followed_artist (user_id, artist_id, followed_at) "
                            "SELECT id, :a, now() - interval '3 days' FROM app_user "
                            "WHERE username = :u RETURNING followed_at"
                        ),
                        {"a": artist_id, "u": username},
                    )
                ).scalar_one()
            again = await client.put(_ARTISTS, params={"id": str(artist_id)}, headers=headers)

        assert again.status_code == 200
        assert again.json()["followed_at"].startswith(original.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"))
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM followed_artist WHERE artist_id = :a"), {"a": artist_id}
            )
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await engine.dispose()
