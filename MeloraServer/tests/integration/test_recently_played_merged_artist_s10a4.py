"""S10a-4 (M24d-2): `GET /me/recently-played` resuelve el artista vivo antes de deduplicar.

Las escuchas se insertan directamente con el id del absorbido en `context_artist_id`: es el
estado que deja una fusion sobre un historial existente (una escucha nueva ya se registra viva).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import (
    insertar_artista,
    insertar_pista_de,
    sembrar,
    sembrar_forma_post_merge,
)
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_artist_identity_pages_i2 import _app, _client, _FakeProvider
from tests.integration.test_external_pages_route import (
    _migrated,  # noqa: F401  (fixture autouse)
    _session,
)

_RECENT = "/api/v1/me/recently-played"


async def _escuchar(
    settings: Settings,
    user_id: uuid.UUID,
    pista: uuid.UUID,
    hace_minutos: int,
    *,
    artista: uuid.UUID | None = None,
) -> None:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
                    "played_ms, duration_ms, context_kind, context_artist_id) "
                    "VALUES (:id, :u, :c, :t, :s, 200000, 200000, :k, :ar)"
                ),
                {
                    "id": uuid.uuid4(),
                    "u": user_id,
                    "c": uuid.uuid4(),
                    "t": pista,
                    "s": datetime.now(timezone.utc) - timedelta(minutes=hace_minutos),
                    "k": "artist" if artista else "search",
                    "ar": artista,
                },
            )
    finally:
        await engine.dispose()


async def _mundo(settings: Settings):
    app = _app(_FakeProvider())
    user_id, headers = await _session(settings, app)
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_post_merge(connection)
        # Otro artista visible: su tarjeta es la que discrimina el orden.
        otro_artista = await insertar_artista(connection, "Artista C")
        mundo["otro_artista"] = otro_artista
        mundo["otra"] = await insertar_pista_de(connection, otro_artista, "Pista de C")

    await sembrar(settings, fill)
    return app, headers, user_id, mundo["par"], mundo["otra"], mundo["otro_artista"]


async def _recientes(app, headers) -> list[dict]:
    async with _client(app) as client:
        respuesta = await client.get(_RECENT, headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["items"]


async def test_id_viejo_y_vivo_dan_una_sola_tarjeta_la_del_superviviente(
    test_db_env: Settings,
) -> None:
    app, headers, user_id, par, _, _ = await _mundo(test_db_env)
    await _escuchar(test_db_env, user_id, par.pista, 30, artista=par.absorbido)
    await _escuchar(test_db_env, user_id, par.pista, 10, artista=par.superviviente)

    items = await _recientes(app, headers)

    artistas = [i for i in items if i["kind"] == "artist"]
    assert [i["artist"]["id"] for i in artistas] == [str(par.superviviente)], items


async def test_la_tarjeta_fusionada_ocupa_el_lugar_de_la_escucha_mas_reciente(
    test_db_env: Settings,
) -> None:
    app, headers, user_id, par, otra, otro_artista = await _mundo(test_db_env)
    # Recencia: vivo (10) > otro artista (20) > viejo (30). Si la tarjeta fusionada se
    # quedara con la fecha de la vieja, C pasaria delante.
    await _escuchar(test_db_env, user_id, par.pista, 30, artista=par.absorbido)
    await _escuchar(test_db_env, user_id, otra, 20, artista=otro_artista)
    await _escuchar(test_db_env, user_id, par.pista, 10, artista=par.superviviente)

    items = await _recientes(app, headers)

    assert [i["artist"]["id"] for i in items] == [str(par.superviviente), str(otro_artista)], items
    ahora = datetime.now(timezone.utc)
    ultima = datetime.fromisoformat(items[0]["last_played_at"].replace("Z", "+00:00"))
    assert ahora - ultima < timedelta(minutes=15), items


async def test_la_escucha_del_absorbido_mas_reciente_adelanta_a_otro_artista(
    test_db_env: Settings,
) -> None:
    app, headers, user_id, par, otra, otro_artista = await _mundo(test_db_env)
    # Recencia: absorbido (5) > otro artista (20) > vivo (30). La traduccion tiene que
    # ocurrir ANTES del dedup: asi la tarjeta unica hereda los 5 min y adelanta a C.
    await _escuchar(test_db_env, user_id, par.pista, 30, artista=par.superviviente)
    await _escuchar(test_db_env, user_id, otra, 20, artista=otro_artista)
    await _escuchar(test_db_env, user_id, par.pista, 5, artista=par.absorbido)

    items = await _recientes(app, headers)

    assert [i["artist"]["id"] for i in items] == [str(par.superviviente), str(otro_artista)], items
    ahora = datetime.now(timezone.utc)
    ultima = datetime.fromisoformat(items[0]["last_played_at"].replace("Z", "+00:00"))
    assert ahora - ultima < timedelta(minutes=15), items


async def test_escucha_con_id_viejo_a_solas_sigue_saliendo_como_el_superviviente(
    test_db_env: Settings,
) -> None:
    app, headers, user_id, par, _, _ = await _mundo(test_db_env)
    await _escuchar(test_db_env, user_id, par.pista, 5, artista=par.absorbido)

    items = await _recientes(app, headers)

    assert [(i["kind"], i["artist"]["id"]) for i in items] == [("artist", str(par.superviviente))]
