"""Los tres endpoints de catálogo contra PostgreSQL real (M6 §7 paso 5,
ADR-0011 §8, §10.1, §10.5 y §10.6).

Sigue el mismo patrón que `test_me_bootstrap.py` y `test_device_sessions.py`:
cuenta real, login por HTTP, y la ruta bajo prueba con el token recibido. Las
filas de catálogo se insertan a mano con el rol `melora_owner` (como
`test_catalog_queries.py` y `test_catalog_availability.py`), porque la
semilla de M6 §5 no es parte de este paso y `melora_app` solo tiene `SELECT`
sobre estas tablas (M6 §2.4).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"


async def _truncate_catalog_tables(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
                        "match_candidate, match_resolution, demo_catalog_row, "
                        "track_recording, track_asset, audio_asset, "
                        "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
                    )
                )
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _truncate_catalog_tables(test_db_env)
    yield
    await _truncate_catalog_tables(test_db_env)


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta(settings: Settings) -> NewUser:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    await create_user(settings, nueva, TEST_KEYRING)
    return nueva


async def _entrar(client: httpx.AsyncClient, cuenta: NewUser) -> str:
    respuesta = await client.post(
        _LOGIN_PATH,
        json={"username": cuenta.username, "password": _PASSWORD, "remember_device": False},
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return respuesta.json()["access_token"]


def _cabecera(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- Inserción directa de filas de catálogo (rol `melora_owner`) ------------


async def _insert_artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :name_normalized, NULL, 1, :now)"
        ),
        {
            "id": artist_id,
            "name": name,
            "name_normalized": name.lower(),
            "now": datetime.now(timezone.utc),
        },
    )
    return artist_id


async def _insert_album(
    connection: AsyncConnection, artist_id: uuid.UUID, *, title: str
) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, :title, :title_normalized, :artist_id, :release_date, "
            "'album', 'standard', NULL, 1, :now)"
        ),
        {
            "id": album_id,
            "title": title,
            "title_normalized": title.lower(),
            "artist_id": artist_id,
            "release_date": date(2021, 6, 1),
            "now": datetime.now(timezone.utc),
        },
    )
    return album_id


async def _insert_track(
    connection: AsyncConnection, artist_id: uuid.UUID, *, title: str
) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :title_normalized, :artist_id, 200000, NULL, "
            "'original', 'explicit', '', NULL, true, :variant_key, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "title": title,
            "title_normalized": title.lower(),
            "artist_id": artist_id,
            "variant_key": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def _link_album_track(
    connection: AsyncConnection, album_id: uuid.UUID, track_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:album_id, :track_id, 1, 1)"
        ),
        {"album_id": album_id, "track_id": track_id},
    )


async def _link_track_artist(
    connection: AsyncConnection, track_id: uuid.UUID, artist_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:track_id, :artist_id, 'primary', 0)"
        ),
        {"track_id": track_id, "artist_id": artist_id},
    )


async def _insert_visible_artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    """Un artista visible (S10): con una pista en `album_track`, sin audio."""
    artist_id = await _insert_artist(connection, name)
    album_id = await _insert_album(connection, artist_id, title=f"Álbum de {name}")
    track_id = await _insert_track(connection, artist_id, title=f"Pista de {name}")
    await _link_album_track(connection, album_id, track_id)
    await _link_track_artist(connection, track_id, artist_id)
    return artist_id


async def _insert_available_asset_for(
    connection: AsyncConnection, track_id: uuid.UUID, *, duration_ms_measured: int = 200000
) -> None:
    """Un `audio_asset` `available` enlazado a `track_id` (M6 §2.3).

    `duration_ms_measured` es distinto por defecto del `duration_ms_canonical`
    de `_insert_track` solo cuando el llamador lo pide explícitamente: D-126
    exige que la fila use la duración medida del audio, no la del catálogo, y
    una prueba que siembra los dos campos con el mismo valor no puede
    distinguir cuál de los dos leyó el código.
    """
    asset_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
            "container, codec, bitrate_bps, sample_rate_hz, channels, "
            "duration_ms_measured, source_kind, source_ref, acquired_at, "
            "acquired_by_source_id, state) "
            "VALUES (:id, :sha256, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
            ":duration_ms_measured, 'youtube_music', 'video-id', :now, NULL, 'available')"
        ),
        {
            "id": asset_id,
            "sha256": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
            "duration_ms_measured": duration_ms_measured,
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:track_id, :asset_id, true, 'auto', :now)"
        ),
        {"track_id": track_id, "asset_id": asset_id, "now": datetime.now(timezone.utc)},
    )


async def _seed_album_con_una_pista(
    test_db_env: Settings,
    *,
    con_asset_disponible: bool = False,
    duration_ms_measured: int = 200000,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Un artista, un álbum y una pista dentro; opcionalmente con audio ya disponible.

    `duration_ms_measured` solo se usa cuando `con_asset_disponible` es
    `True`; el valor por defecto coincide con el `duration_ms_canonical` de
    `_insert_track` (ver `_insert_available_asset_for`).
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection, "Artista de Prueba")
                album_id = await _insert_album(connection, artist_id, title="Álbum de Prueba")
                track_id = await _insert_track(connection, artist_id, title="Pista de Prueba")
                await _link_album_track(connection, album_id, track_id)
                await _link_track_artist(connection, track_id, artist_id)
                if con_asset_disponible:
                    await _insert_available_asset_for(
                        connection, track_id, duration_ms_measured=duration_ms_measured
                    )
    finally:
        await engine.dispose()
    return artist_id, album_id, track_id


# --- Sesión obligatoria en los tres --------------------------------------


async def test_listar_artistas_sin_token_falla_como_cualquier_ruta_autenticada(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        respuesta = await client.get("/api/v1/artists")
    assert respuesta.status_code == 401
    assert respuesta.json()["code"].startswith("auth.")


async def test_ver_artista_sin_token_falla_como_cualquier_ruta_autenticada(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        respuesta = await client.get(f"/api/v1/artists/{uuid.uuid4()}")
    assert respuesta.status_code == 401
    assert respuesta.json()["code"].startswith("auth.")


async def test_ver_album_sin_token_falla_como_cualquier_ruta_autenticada(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        respuesta = await client.get(f"/api/v1/albums/{uuid.uuid4()}")
    assert respuesta.status_code == 401
    assert respuesta.json()["code"].startswith("auth.")


# --- Paginación de artistas, por HTTP ----------------------------------------


async def test_paginacion_con_limit_2_visita_cada_artista_una_vez(
    test_db_env: Settings,
) -> None:
    nombres = ["Björk", "ABBA", "Zeta Band", "Muse", "Air"]
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                esperados = {
                    await _insert_visible_artist(connection, nombre) for nombre in nombres
                }
    finally:
        await engine.dispose()

    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        cabecera = _cabecera(token)

        vistos: list[str] = []
        cursor: str | None = None
        paginas = 0
        ultimo_next_cursor: str | None = "sin-inicializar"
        while True:
            parametros: dict[str, object] = {"limit": 2}
            if cursor is not None:
                parametros["cursor"] = cursor
            respuesta = await client.get(
                "/api/v1/artists", params=parametros, headers=cabecera
            )
            assert respuesta.status_code == 200
            cuerpo = respuesta.json()
            assert len(cuerpo["items"]) <= 2
            vistos.extend(item["id"] for item in cuerpo["items"])
            paginas += 1
            ultimo_next_cursor = cuerpo["next_cursor"]
            if ultimo_next_cursor is None:
                break
            cursor = ultimo_next_cursor
            assert paginas <= len(nombres) + 1

    assert {uuid.UUID(v) for v in vistos} == esperados
    assert len(vistos) == len(set(vistos))
    assert ultimo_next_cursor is None


async def test_un_cursor_manipulado_da_400_no_500(test_db_env: Settings) -> None:
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(
            "/api/v1/artists",
            params={"cursor": "no-es-base64url-valido-!!"},
            headers=_cabecera(token),
        )

    assert respuesta.status_code == 400
    cuerpo = respuesta.json()
    assert cuerpo["status"] == 400
    assert cuerpo["code"]
    assert respuesta.headers["content-type"].startswith("application/problem+json")


async def test_limit_500_se_recorta_y_no_da_error(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await _insert_visible_artist(connection, "Solo Artist")
    finally:
        await engine.dispose()

    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(
            "/api/v1/artists", params={"limit": 500}, headers=_cabecera(token)
        )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert len(cuerpo["items"]) == 1
    assert cuerpo["next_cursor"] is None


# --- El álbum: forma exacta de `TrackListItem` -------------------------------


async def test_album_sin_audio_trae_la_forma_exacta_de_trackListItem(
    test_db_env: Settings,
) -> None:
    artist_id, album_id, track_id = await _seed_album_con_una_pista(test_db_env)
    _artist_id = artist_id
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()

    # Vista única (§2.3): la cabecera va anidada bajo `album`.
    assert cuerpo["source"] == "catalog"
    assert cuerpo["album"]["canonical_ref"] == str(album_id)
    assert "browse_id" not in cuerpo
    assert_pending_virtual_artwork(cuerpo["album"]["artwork"])
    # El nombre del artista principal viaja en el cuerpo, no se deduce.
    # Sin este campo el cliente lo rebuscaba entre los artistas de las pistas,
    # que deja la cabecera en blanco justo en un álbum sin pistas.
    (artista,) = cuerpo["album"]["artists"]
    assert artista["id"] == str(_artist_id)
    assert artista["name"] == "Artista de Prueba"
    assert cuerpo["track_list"] == {
        "kind": "album",
        "id": str(album_id),
        "supports_bulk_download": True,
        "revision": None,
    }
    assert cuerpo["download_summary"] == {
        "total": 1,
        "available": 0,
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    }

    assert len(cuerpo["items"]) == 1
    item = cuerpo["items"][0]
    assert set(item) == {
        "item_id",
        "position",
        "track",
        "user_state",
        "availability",
        "playback_state",
        "download_progress",
        "acquisition_job",
        "pick_ref",
        "failure",
        "available_actions",
        "audio",
    }
    # `audio` está siempre presente y vale `null` cuando no hay asset
    # reproducible (ADR-0011 §7.1). Esta prueba es la del álbum **sin** audio,
    # así que es justo aquí donde se afirma el caso nulo: la clave no se omite,
    # porque un cliente que distingue "falta la clave" de "vale null" acaba
    # dependiendo del estado de descarga para saber si puede reproducir.
    assert item["audio"] is None
    # ADR-0011 §10.1: la identidad de la fila es su **posición**, y
    # explícitamente **no** el `track_id`. Se afirma la desigualdad además de
    # la forma: publicar el id de la pista aquí funcionaría en un álbum y se
    # rompería en M9, donde una playlist puede repetir la misma pista.
    assert item["item_id"] == "1-1"
    assert item["item_id"] != str(track_id)
    assert item["position"] == 1
    assert item["availability"] == "not_available"
    assert item["playback_state"] == "idle"
    assert item["download_progress"] is None
    assert item["acquisition_job"] is False
    assert item["pick_ref"] is None
    assert item["failure"] is None
    # M13: la cuenta de prueba es `Role.LISTENER`, que trae `downloads.request`
    # de serie (D-05), y la fila está `not_available` -- la única acción que
    # `_ACTIONS_BY_AVAILABILITY` ofrece ahí es `download`. Antes de M13 esto
    # afirmaba `== []` porque `SERVED_ACTIONS` estaba vacío; con el segundo
    # candado también abierto, el resultado correcto es que aparezca.
    assert item["available_actions"] == ["download", "like", "add_to_playlist"]
    assert item["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}
    assert item["track"]["availability"] == "metadata_only"
    assert_pending_virtual_artwork(item["track"]["artwork"])
    assert_pending_virtual_artwork(item["track"]["album"]["artwork"])
    assert item["track"]["isrc"] is None


async def test_sin_downloads_request_no_aparece_download_en_la_fila(
    test_db_env: Settings,
) -> None:
    """D-05: sin `downloads.request` no aparece `download`, aunque la fila
    esté `not_available` y `download` sea una acción servida.

    Es el lado negativo de `test_album_sin_audio_trae_la_forma_exacta_de_
    trackListItem`. Sin esta prueba, un servidor que ignorase los permisos
    por completo -- o que los resolviese mal -- pasaría igual la prueba
    positiva con cualquier cuenta `LISTENER` (el paquete del rol ya trae el
    permiso) y solo esta revocación individual lo distingue de verdad.
    `available_actions()` falla cerrado (ninguna entrada -> no se emite), así
    que un botón visible aquí es exactamente el que el `POST
    /me/downloads` rechazaría con `403`.
    """
    _artist_id, album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    cuenta = await _cuenta(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO user_permission_grant "
                        "(user_id, permission, granted, created_at) "
                        "SELECT id, 'downloads.request', false, now() "
                        "FROM app_user WHERE username = :username"
                    ),
                    {"username": cuenta.username},
                )
    finally:
        await engine.dispose()

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    item = respuesta.json()["items"][0]
    assert item["availability"] == "not_available"
    assert "download" not in item["available_actions"]
    assert item["available_actions"] == ["like", "add_to_playlist"]  # M9 S6, M10 S7: no dependen de downloads.request


async def test_album_con_asset_disponible_se_ve_available_en_track_y_en_fila(
    test_db_env: Settings,
) -> None:
    _artist_id, album_id, _track_id = await _seed_album_con_una_pista(
        test_db_env, con_asset_disponible=True, duration_ms_measured=191000
    )
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    item = respuesta.json()["items"][0]
    assert item["track"]["availability"] == "available"
    assert item["availability"] == "available"
    assert respuesta.json()["download_summary"]["available"] == 1
    # D-126: la referencia de audio lleva la duración **medida** del fichero
    # (`audio_asset.duration_ms_measured`), no la `duration_ms_canonical` del
    # catálogo (`_insert_track` la siembra en 200000). Se siembran distintas
    # a propósito -- 191000 frente a 200000 -- para que confundir una fuente
    # con la otra rompa esta aserción.
    assert item["audio"]["asset_id"]
    assert item["audio"]["duration_ms"] == 191000
    assert item["audio"]["duration_ms"] != item["track"]["duration_ms"]


# --- `user_state` del álbum: del solicitante, una consulta por página ---------


async def _seed_album_con_dos_pistas(
    test_db_env: Settings,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection, "Artista de Prueba")
                album_id = await _insert_album(connection, artist_id, title="Álbum de Prueba")
                first = await _insert_track(connection, artist_id, title="Primera")
                second = await _insert_track(connection, artist_id, title="Segunda")
                await _link_album_track(connection, album_id, first)
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album_id, :track_id, 1, 2)"
                    ),
                    {"album_id": album_id, "track_id": second},
                )
                await _link_track_artist(connection, first, artist_id)
                await _link_track_artist(connection, second, artist_id)
    finally:
        await engine.dispose()
    return album_id, first, second


async def _cuenta_con_id(settings: Settings) -> tuple[NewUser, uuid.UUID]:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    return nueva, await create_user(settings, nueva, TEST_KEYRING)


async def _dar_like(settings: Settings, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
                {"u": user_id, "t": track_id},
            )
    finally:
        await engine.dispose()


async def test_album_la_pista_likeada_sale_is_liked_solo_para_quien_la_likeo(
    test_db_env: Settings,
) -> None:
    album_id, liked, _other_track = await _seed_album_con_dos_pistas(test_db_env)
    owner_account, owner_id = await _cuenta_con_id(test_db_env)
    stranger_account, _ = await _cuenta_con_id(test_db_env)
    await _dar_like(test_db_env, owner_id, liked)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        owner_token = await _entrar(client, owner_account)
        stranger_token = await _entrar(client, stranger_account)
        mine = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(owner_token))
        theirs = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(stranger_token))

    assert mine.status_code == theirs.status_code == 200
    my_first, my_second = mine.json()["items"]
    assert my_first["user_state"]["is_liked"] is True
    assert my_first["user_state"]["in_library"] is True
    assert my_first["user_state"]["added_at"].endswith("Z")
    assert my_second["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}
    for item in theirs.json()["items"]:
        assert item["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}


async def test_album_carga_el_estado_del_solicitante_una_sola_vez_por_pagina(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.interfaces.http.routes import catalog as catalog_routes

    album_id, first, second = await _seed_album_con_dos_pistas(test_db_env)
    account, user_id = await _cuenta_con_id(test_db_env)
    calls: list[list[uuid.UUID]] = []
    original = catalog_routes.load_user_states

    async def counting(connection, requested_user_id, track_ids):  # type: ignore[no-untyped-def]
        assert requested_user_id == user_id
        calls.append(list(track_ids))
        return await original(connection, requested_user_id, track_ids)

    monkeypatch.setattr(catalog_routes, "load_user_states", counting)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, account)
        respuesta = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    assert calls == [[first, second]]


# --- Cabecera de álbum y artista: guardado/seguido y acción (M10 §2.2.5) -----


async def _ejecutar(settings: Settings, sql: str, params: dict[str, object]) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    finally:
        await engine.dispose()


async def _guardar_album(settings: Settings, user_id: uuid.UUID, album_id: uuid.UUID) -> None:
    await _ejecutar(
        settings,
        "INSERT INTO saved_album (user_id, album_id) VALUES (:u, :a)",
        {"u": user_id, "a": album_id},
    )


async def _seguir_artista(settings: Settings, user_id: uuid.UUID, artist_id: uuid.UUID) -> None:
    await _ejecutar(
        settings,
        "INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)",
        {"u": user_id, "a": artist_id},
    )


async def _quitar_gestion_de_biblioteca(settings: Settings, user_id: uuid.UUID) -> None:
    await _ejecutar(
        settings,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'library.manage.own', false, now())",
        {"u": user_id},
    )


async def test_album_guardado_sale_is_saved_solo_para_quien_lo_guardo(
    test_db_env: Settings,
) -> None:
    _artist_id, album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    owner_account, owner_id = await _cuenta_con_id(test_db_env)
    stranger_account, _ = await _cuenta_con_id(test_db_env)
    await _guardar_album(test_db_env, owner_id, album_id)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        owner_token = await _entrar(client, owner_account)
        stranger_token = await _entrar(client, stranger_account)
        mine = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(owner_token))
        theirs = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(stranger_token))

    assert mine.status_code == theirs.status_code == 200
    assert mine.json()["user_state"]["is_saved"] is True
    assert mine.json()["user_state"]["saved_at"].endswith("Z")
    assert theirs.json()["user_state"] == {"is_saved": False, "saved_at": None}
    assert mine.json()["available_actions"] == ["save_album"]
    assert theirs.json()["available_actions"] == ["save_album"]


async def test_album_sin_library_manage_own_no_anuncia_save_album(
    test_db_env: Settings,
) -> None:
    _artist_id, album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    account, user_id = await _cuenta_con_id(test_db_env)
    await _quitar_gestion_de_biblioteca(test_db_env, user_id)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, account)
        respuesta = await client.get(f"/api/v1/albums/{album_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    assert respuesta.json()["available_actions"] == []
    assert respuesta.json()["user_state"] == {"is_saved": False, "saved_at": None}


async def test_artista_seguido_sale_is_followed_solo_para_quien_lo_sigue(
    test_db_env: Settings,
) -> None:
    artist_id, _album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    owner_account, owner_id = await _cuenta_con_id(test_db_env)
    stranger_account, _ = await _cuenta_con_id(test_db_env)
    await _seguir_artista(test_db_env, owner_id, artist_id)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        owner_token = await _entrar(client, owner_account)
        stranger_token = await _entrar(client, stranger_account)
        mine = await client.get(f"/api/v1/artists/{artist_id}", headers=_cabecera(owner_token))
        theirs = await client.get(f"/api/v1/artists/{artist_id}", headers=_cabecera(stranger_token))

    assert mine.status_code == theirs.status_code == 200
    assert mine.json()["user_state"]["is_followed"] is True
    assert mine.json()["user_state"]["followed_at"].endswith("Z")
    assert theirs.json()["user_state"] == {"is_followed": False, "followed_at": None}
    assert mine.json()["available_actions"] == ["follow_artist"]
    assert theirs.json()["available_actions"] == ["follow_artist"]


async def test_artista_sin_library_manage_own_no_anuncia_follow_artist(
    test_db_env: Settings,
) -> None:
    artist_id, _album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    account, user_id = await _cuenta_con_id(test_db_env)
    await _quitar_gestion_de_biblioteca(test_db_env, user_id)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, account)
        respuesta = await client.get(f"/api/v1/artists/{artist_id}", headers=_cabecera(token))

    assert respuesta.status_code == 200
    assert respuesta.json()["available_actions"] == []
    assert respuesta.json()["user_state"] == {"is_followed": False, "followed_at": None}


# --- Artista y álbum desconocidos --------------------------------------------


async def test_artista_desconocido_da_404_problem_json(test_db_env: Settings) -> None:
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(
            f"/api/v1/artists/{uuid.uuid4()}", headers=_cabecera(token)
        )

    assert respuesta.status_code == 404
    cuerpo = respuesta.json()
    assert cuerpo["status"] == 404
    assert cuerpo["code"] == "not_found"
    assert respuesta.headers["content-type"].startswith("application/problem+json")


async def test_album_desconocido_da_404_problem_json(test_db_env: Settings) -> None:
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(
            f"/api/v1/albums/{uuid.uuid4()}", headers=_cabecera(token)
        )

    assert respuesta.status_code == 404
    cuerpo = respuesta.json()
    assert cuerpo["status"] == 404
    assert cuerpo["code"] == "album.not_found"
    assert respuesta.headers["content-type"].startswith("application/problem+json")


# --- Nada que huela a atribución ni a matching (ADR-0011 §8) ----------------


async def test_ninguna_respuesta_de_catalogo_menciona_atribucion_ni_matching(
    test_db_env: Settings,
) -> None:
    artist_id, album_id, _track_id = await _seed_album_con_una_pista(test_db_env)
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        cabecera = _cabecera(token)
        respuestas = [
            await client.get("/api/v1/artists", headers=cabecera),
            await client.get(f"/api/v1/artists/{artist_id}", headers=cabecera),
            await client.get(f"/api/v1/albums/{album_id}", headers=cabecera),
        ]

    for respuesta in respuestas:
        assert respuesta.status_code == 200
        crudo = respuesta.text
        assert "requested_by" not in crudo
        assert "external_identit" not in crudo
        assert "match" not in crudo


async def test_una_fila_de_artista_lleva_su_referencia_de_caratula(
    test_db_env: Settings
) -> None:
    """El campo existe y viaja vacío, igual que en álbum y en pista (D-98).

    Faltaba solo en la fila de artista, y esa asimetría es la que hace que un
    cliente escriba dos rutas de lectura para el mismo concepto y que una de
    las dos se quede sin imagen el día que las carátulas lleguen de verdad.
    """
    await _seed_album_con_una_pista(test_db_env)
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get("/api/v1/artists", headers=_cabecera(token))

    assert respuesta.status_code == 200
    fila = respuesta.json()["items"][0]
    assert set(fila) == {"id", "name", "disambiguation", "artwork"}
    assert_pending_virtual_artwork(fila["artwork"])


@pytest.mark.parametrize("con_asset_disponible", [False, True])
async def test_el_resumen_es_exactamente_la_agregacion_de_las_filas(
    test_db_env: Settings, con_asset_disponible: bool
) -> None:
    """`download_summary` no puede discrepar de `items[]` (ADR-0011 §10.5).

    El resumen se define como la agregación de `track_list_item.availability`
    **tal como la ve ese usuario**, y de ahí sale la garantía de privacidad de
    D-83: si la fila está bien enmascarada, el contador no puede filtrar,
    porque no tiene otra fuente.

    Esta prueba comprueba esa propiedad **desde la respuesta**, no desde el
    código: recuenta `items[]` y exige que cuadre con `download_summary`. Así
    no depende de cómo esté implementado por dentro, y caza la divergencia que
    existía cuando el resumen derivaba la disponibilidad por segunda vez en su
    propio bloque -- dos literales idénticos hoy, y una fila `downloading` con
    un contador a `0` el día que M13 rellenara solo uno de los dos.
    """
    _artist_id, album_id, _track_id = await _seed_album_con_una_pista(
        test_db_env, con_asset_disponible=con_asset_disponible
    )
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token)
        )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    resumen = cuerpo["download_summary"]
    filas = [item["availability"] for item in cuerpo["items"]]

    assert resumen["total"] == len(filas)
    # Las claves del resumen son las mismas de §10.2, más `cancelled`, que no
    # tiene fuente en la fila (es bookkeeping del bulk de M14).
    for clave in ("available", "downloading", "queued", "needs_pick", "failed"):
        assert resumen[clave] == filas.count(clave), (
            f"el contador `{clave}` no cuadra con las filas: "
            f"resumen={resumen[clave]}, filas={filas.count(clave)}"
        )
