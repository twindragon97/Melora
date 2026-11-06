"""Visibilidad de artistas (S10, ADR-0020 §3.1.2) contra PostgreSQL real.

Un artista sale en el listado y en su página directa solo si tiene audio
`available` en alguna pista suya o aparece (en `track_artist`) en una pista
con `album_track`. Uno oculto da 404 en `GET /api/v1/artists/{id}`, igual que
uno inexistente.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.queries import CatalogStore, UnknownArtistError
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _truncate(test_db_env)
    yield
    await _truncate(test_db_env)


async def _truncate(settings: Settings) -> None:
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


async def _artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :n, NULL, 1, :now)"
        ),
        {"id": artist_id, "name": name, "n": name.lower(), "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def _track(
    connection: AsyncConnection, primary_artist_id: uuid.UUID, *, title: str
) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :t, :t, :a, 200000, NULL, 'original', 'explicit', '', "
            "NULL, true, :vk, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "t": title.lower(),
            "a": primary_artist_id,
            "vk": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def _credit(
    connection: AsyncConnection,
    track_id: uuid.UUID,
    artist_id: uuid.UUID,
    *,
    role: str,
    position: int,
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:t, :a, :r, :p)"
        ),
        {"t": track_id, "a": artist_id, "r": role, "p": position},
    )


async def _asset(connection: AsyncConnection, track_id: uuid.UUID, *, state: str) -> None:
    asset_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
            "container, codec, bitrate_bps, sample_rate_hz, channels, "
            "duration_ms_measured, source_kind, source_ref, acquired_at, "
            "acquired_by_source_id, state) "
            "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
            "200000, 'youtube_music', 'video-id', :now, NULL, :state)"
        ),
        {"id": asset_id, "sha": uuid.uuid4().hex, "now": datetime.now(timezone.utc), "state": state},
    )
    await connection.execute(
        text(
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:t, :a, true, 'auto', :now)"
        ),
        {"t": track_id, "a": asset_id, "now": datetime.now(timezone.utc)},
    )


async def _album_with_track(
    connection: AsyncConnection, album_artist_id: uuid.UUID, track_id: uuid.UUID
) -> None:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, 'Álbum', 'álbum', :a, NULL, 'album', 'standard', NULL, 1, :now)"
        ),
        {"id": album_id, "a": album_artist_id, "now": datetime.now(timezone.utc)},
    )
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:al, :t, 1, 1)"
        ),
        {"al": album_id, "t": track_id},
    )


async def _seed(settings: Settings) -> dict[str, uuid.UUID]:
    """Seis artistas, cada uno en un caso de la regla; devuelve sus ids por clave."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    ids: dict[str, uuid.UUID] = {}
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                for key in (
                    "con_audio",
                    "descargando",
                    "audio_en_otros_estados",
                    "principal",
                    "invitado",
                    "sin_nada",
                ):
                    ids[key] = await _artist(connection, key)

                # (a) audio available, sin album_track
                pista = await _track(connection, ids["con_audio"], title="a")
                await _credit(connection, pista, ids["con_audio"], role="primary", position=0)
                await _asset(connection, pista, state="available")

                # asset solo en `downloading`
                pista = await _track(connection, ids["descargando"], title="b")
                await _credit(connection, pista, ids["descargando"], role="primary", position=0)
                await _asset(connection, pista, state="downloading")

                # assets en estados que tampoco destapan
                pista = await _track(connection, ids["audio_en_otros_estados"], title="c")
                await _credit(
                    connection, pista, ids["audio_en_otros_estados"], role="primary", position=0
                )
                await _asset(connection, pista, state="quarantined")
                await _asset(connection, pista, state="missing")

                # (b) invitado en una pista con album_track de otro artista
                pista = await _track(connection, ids["principal"], title="d")
                await _credit(connection, pista, ids["principal"], role="primary", position=0)
                await _credit(connection, pista, ids["invitado"], role="featured", position=1)
                await _album_with_track(connection, ids["principal"], pista)

                # sin audio, sin album_track: pista suelta (como la crea una búsqueda)
                pista = await _track(connection, ids["sin_nada"], title="e")
                await _credit(connection, pista, ids["sin_nada"], role="primary", position=0)
    finally:
        await engine.dispose()
    return ids


async def _listed_ids(settings: Settings) -> set[uuid.UUID]:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(engine)
        pagina = await store.list_artists(limit=50)
        assert pagina.next_cursor is None
        return {item.id for item in pagina.items}
    finally:
        await engine.dispose()


async def test_el_listado_muestra_solo_artistas_con_audio_o_con_album_track(
    test_db_env: Settings,
) -> None:
    ids = await _seed(test_db_env)

    visibles = await _listed_ids(test_db_env)

    assert visibles == {ids["con_audio"], ids["principal"], ids["invitado"]}


async def test_la_pagina_directa_de_un_artista_visible_responde_y_la_de_uno_oculto_no(
    test_db_env: Settings,
) -> None:
    ids = await _seed(test_db_env)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(engine)
        for clave in ("con_audio", "principal", "invitado"):
            detalle = await store.get_artist_with_albums(ids[clave])
            assert detalle.id == ids[clave]
        for clave in ("descargando", "audio_en_otros_estados", "sin_nada"):
            with pytest.raises(UnknownArtistError):
                await store.get_artist_with_albums(ids[clave])
    finally:
        await engine.dispose()


async def test_http_un_artista_oculto_da_404_igual_que_uno_inexistente(
    test_db_env: Settings,
) -> None:
    ids = await _seed(test_db_env)
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    cuenta = NewUser(
        username=nombre, email=f"{nombre}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    await create_user(test_db_env, cuenta, TEST_KEYRING)

    app = create_app(settings=test_db_env)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": nombre, "password": _PASSWORD, "remember_device": False},
        )
        assert login.status_code == 200
        cabecera = {"Authorization": f"Bearer {login.json()['access_token']}"}

        oculto = await client.get(f"/api/v1/artists/{ids['sin_nada']}", headers=cabecera)
        inexistente = await client.get(f"/api/v1/artists/{uuid.uuid4()}", headers=cabecera)
        visible = await client.get(f"/api/v1/artists/{ids['invitado']}", headers=cabecera)
        listado = await client.get("/api/v1/artists", params={"limit": 50}, headers=cabecera)

    assert oculto.status_code == 404
    assert oculto.json()["code"] == inexistente.json()["code"] == "not_found"
    assert oculto.json()["status"] == inexistente.json()["status"] == 404
    assert visible.status_code == 200
    ids_listados = {uuid.UUID(item["id"]) for item in listado.json()["items"]}
    assert ids["sin_nada"] not in ids_listados
    assert ids["invitado"] in ids_listados
