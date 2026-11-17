"""S10a-3 (M24d-2): `POST /me/listens` (contexto de artista) y `POST /me/radios` (artista) con un artista fusionado."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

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
from tests.integration.test_listens_route import _item

_LISTENS = "/api/v1/me/listens"
_RADIOS = "/api/v1/me/radios"


async def _mundo(settings: Settings):
    app = _app(_FakeProvider())
    user_id, headers = await _session(settings, app)
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_post_merge(connection)

    await sembrar(settings, fill)
    # La radio exige cuenta de Last.fm vinculada y estado de demanda (como `_linked_user` de la radio).
    await _consulta_escritura(
        settings,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
        "session_key_ciphertext, session_key_key_version, status) "
        "VALUES (:u, :n, :n, '\\x00', 1, 'linked')",
        u=user_id,
        n=f"lfm{uuid.uuid4().hex[:10]}",
    )
    await _consulta_escritura(
        settings,
        "INSERT INTO mix_generation_state (user_id, demand, not_before) "
        "VALUES (:u, 'none', now() - interval '1 hour')",
        u=user_id,
    )
    return app, headers, user_id, mundo["par"]


async def _consulta_escritura(settings: Settings, sql: str, **params) -> None:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    finally:
        await engine.dispose()


async def _consulta(settings: Settings, sql: str, **params):
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            return [tuple(fila) for fila in await connection.execute(text(sql), params)]
    finally:
        await engine.dispose()


async def _escuchas(settings: Settings, user_id: uuid.UUID):
    return await _consulta(
        settings,
        "SELECT context_kind, context_artist_id FROM listen WHERE user_id = :u ORDER BY started_at",
        u=user_id,
    )


async def _post(app, headers, path: str, cuerpo: dict) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(path, headers=headers, json=cuerpo)


def _contexto(artist_id: uuid.UUID) -> dict:
    return {"kind": "artist", "id": str(artist_id)}


async def test_escucha_con_contexto_de_artista_viejo_conserva_el_contexto_y_cuenta_para_el_vivo(
    test_db_env: Settings,
) -> None:
    app, headers, user_id, par = await _mundo(test_db_env)

    respuesta = await _post(
        app, headers, _LISTENS, {"items": [_item(par.pista, context=_contexto(par.absorbido))]}
    )

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["results"][0]["status"] != "rejected", respuesta.text
    assert await _escuchas(test_db_env, user_id) == [("artist", par.superviviente)]


async def test_lote_mixto_cada_escucha_conserva_su_contexto(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env)
    base = datetime.now(timezone.utc) - timedelta(minutes=60)
    items = [
        _item(par.pista, started_at=base, context=_contexto(par.absorbido)),
        _item(par.pista, started_at=base + timedelta(minutes=10), context=_contexto(par.superviviente)),
        _item(par.pista, started_at=base + timedelta(minutes=20), context={"kind": "search"}),
        _item(par.pista, started_at=base + timedelta(minutes=30), context=_contexto(par.absorbido)),
    ]

    respuesta = await _post(app, headers, _LISTENS, {"items": items})

    assert respuesta.status_code == 200, respuesta.text
    assert await _escuchas(test_db_env, user_id) == [
        ("artist", par.superviviente),
        ("artist", par.superviviente),
        ("search", None),
        ("artist", par.superviviente),
    ]


async def test_contexto_de_artista_inexistente_sigue_cayendo_a_other(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env)

    respuesta = await _post(
        app, headers, _LISTENS, {"items": [_item(par.pista, context=_contexto(uuid.uuid4()))]}
    )

    assert respuesta.status_code == 200, respuesta.text
    assert await _escuchas(test_db_env, user_id) == [("other", None)]


async def test_radio_de_artista_con_id_viejo_se_siembra_con_el_vivo(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env)

    respuesta = await _post(
        app, headers, _RADIOS, {"entry_kind": "artist", "entry_id": str(par.absorbido)}
    )

    assert respuesta.status_code in (200, 202), respuesta.text
    filas = await _consulta(
        test_db_env,
        "SELECT entry_ref, seed_key, seed_name FROM mix WHERE user_id = :u AND kind = 'radio'",
        u=user_id,
    )
    assert len(filas) == 1, filas
    entry_ref, seed_key, seed_name = filas[0]
    assert entry_ref == par.superviviente
    assert seed_name == "Artista B", filas
    assert str(par.absorbido) not in (str(entry_ref), str(seed_key)), filas


async def test_radio_de_pista_sigue_sembrando_con_la_pista_pedida(test_db_env: Settings) -> None:
    app, headers, user_id, par = await _mundo(test_db_env)

    respuesta = await _post(app, headers, _RADIOS, {"entry_kind": "track", "entry_id": str(par.pista)})

    assert respuesta.status_code in (200, 202), respuesta.text
    filas = await _consulta(
        test_db_env, "SELECT entry_ref FROM mix WHERE user_id = :u AND kind = 'radio'", u=user_id
    )
    assert filas == [(par.pista,)]
