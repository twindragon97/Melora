"""S10a-2 (M24d-2): `PUT`/`DELETE /me/library/artists` con el id de un artista fusionado."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import text

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import sembrar, sembrar_forma_post_merge
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_artist_identity_pages_i2 import _app, _client, _FakeProvider
from tests.integration.test_external_pages_route import (
    _migrated,  # noqa: F401  (fixture autouse)
    _session,
)

_ARTISTS = "/api/v1/me/library/artists"


async def _mundo(settings: Settings, *, ya_seguia: bool):
    app = _app(_FakeProvider())
    user_id, headers = await _session(settings, app)
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_post_merge(
            connection, seguido_por=user_id if ya_seguia else None
        )

    await sembrar(settings, fill)
    return app, headers, user_id, mundo["par"]


async def _llamar(app, headers, metodo: str, artist_id: uuid.UUID) -> httpx.Response:
    async with _client(app) as client:
        return await client.request(
            metodo, _ARTISTS, params={"id": str(artist_id)}, headers=headers
        )


async def _filas(settings: Settings, user_id: uuid.UUID) -> list[tuple[uuid.UUID, object]]:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT artist_id, followed_at FROM followed_artist WHERE user_id = :u"),
                {"u": user_id},
            )
            return [(fila[0], fila[1]) for fila in result]
    finally:
        await engine.dispose()


async def test_put_con_id_viejo_sigue_a_b_y_no_a(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env, ya_seguia=False)

    respuesta = await _llamar(app, headers, "PUT", par.absorbido)

    assert respuesta.status_code == 200, respuesta.text
    assert [fila[0] for fila in await _filas(test_db_env, user_id)] == [par.superviviente]


async def test_put_con_id_viejo_y_ya_seguia_a_b_conserva_la_fecha(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env, ya_seguia=True)
    (antes,) = await _filas(test_db_env, user_id)

    respuesta = await _llamar(app, headers, "PUT", par.absorbido)

    assert respuesta.status_code == 200, respuesta.text
    despues = await _filas(test_db_env, user_id)
    assert despues == [antes]
    assert respuesta.json()["followed_at"].startswith(antes[1].strftime("%Y-%m-%dT%H:%M:%S"))


async def test_delete_con_id_viejo_quita_de_verdad_el_follow_de_b(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env, ya_seguia=True)
    assert len(await _filas(test_db_env, user_id)) == 1

    respuesta = await _llamar(app, headers, "DELETE", par.absorbido)

    assert respuesta.status_code == 204
    assert await _filas(test_db_env, user_id) == []


async def test_put_de_un_artista_inexistente_sigue_dando_404(test_db_env: Settings) -> None:
    app, headers, user_id, _ = await _mundo(test_db_env, ya_seguia=False)

    respuesta = await _llamar(app, headers, "PUT", uuid.uuid4())

    assert respuesta.status_code == 404
    assert await _filas(test_db_env, user_id) == []
