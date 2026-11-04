"""`catalog/queries.py:CatalogStore` contra PostgreSQL real (M6 §7 paso 3).

Cursor de verdad, con datos de verdad: un recorrido completo con `limit=2` de
una tabla con datos, un cursor corrupto que tiene que fallar limpio, y las
dos consultas de detalle (artista+discografía, álbum+pistas) con la variante
y la disponibilidad ya proyectadas.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import (
    CatalogStore,
    InvalidCursorError,
    UnknownAlbumError,
    UnknownArtistError,
)
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings


async def _truncate_catalog_tables(settings: Settings) -> None:
    """Vacía las ocho tablas de catálogo, en una sola sentencia (como
    `test_owner_bootstrap.py:_truncate_identity_tables`): Postgres exige que
    toda tabla con una FK hacia otra de la lista se trunque en la misma
    sentencia. `artist`/`album`/`track` no están aisladas por usuario (son
    catálogo compartido, no biblioteca privada), así que dos pruebas de este
    módulo que insertan filas sin aislamiento se contaminarían la una a la
    otra en la lectura "todos los artistas" si no se limpiara entre pruebas.
    """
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
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    *,
    title: str,
    release_date: date | None,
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
            "release_date": release_date,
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
    connection: AsyncConnection,
    album_id: uuid.UUID,
    track_id: uuid.UUID,
    *,
    disc_no: int,
    track_no: int,
) -> None:
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:album_id, :track_id, :disc_no, :track_no)"
        ),
        {"album_id": album_id, "track_id": track_id, "disc_no": disc_no, "track_no": track_no},
    )


async def _link_track_artist(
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
            "VALUES (:track_id, :artist_id, :role, :position)"
        ),
        {"track_id": track_id, "artist_id": artist_id, "role": role, "position": position},
    )


async def _insert_visible_artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    """Un artista visible (S10): con una pista en `album_track`, sin audio.

    Las pruebas de paginación y de límite necesitan artistas que el listado
    devuelva; desde S10 uno sin audio ni `album_track` queda oculto.
    """
    artist_id = await _insert_artist(connection, name)
    album_id = await _insert_album(
        connection, artist_id, title=f"Álbum de {name}", release_date=None
    )
    track_id = await _insert_track(connection, artist_id, title=f"Pista de {name}")
    await _link_album_track(connection, album_id, track_id, disc_no=1, track_no=1)
    await _link_track_artist(connection, track_id, artist_id, role="primary", position=0)
    return artist_id


async def test_recorrido_completo_con_limit_2_visita_cada_artista_una_vez(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    nombres = ["Björk", "ABBA", "Zeta Band", "Muse", "Air"]
    try:
        async with owner_engine.connect() as connection:
            async with connection.begin():
                ids_esperados = {
                    await _insert_visible_artist(connection, nombre) for nombre in nombres
                }
    finally:
        await owner_engine.dispose()

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        vistos: list[uuid.UUID] = []
        cursor: str | None = None
        paginas = 0
        while True:
            pagina = await store.list_artists(limit=2, cursor=cursor)
            assert len(pagina.items) <= 2
            vistos.extend(item.id for item in pagina.items)
            paginas += 1
            if pagina.next_cursor is None:
                break
            cursor = pagina.next_cursor
            assert paginas <= len(nombres) + 1, "la paginación no debería dar más vueltas que datos"
    finally:
        await app_engine.dispose()

    assert set(vistos) == ids_esperados
    assert len(vistos) == len(set(vistos)), "ningún artista debe repetirse entre páginas"


async def test_un_cursor_corrupto_es_un_error_de_dominio_limpio(test_db_env: Settings) -> None:
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        with pytest.raises(InvalidCursorError):
            await store.list_artists(cursor="no-es-base64url-valido-!!")
    finally:
        await app_engine.dispose()


async def test_un_limit_por_encima_de_200_se_recorta(test_db_env: Settings) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.connect() as connection:
            async with connection.begin():
                await _insert_visible_artist(connection, "Solo Artist")
    finally:
        await owner_engine.dispose()

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        # Con un solo artista en la base, `limit=500` y `limit=200` deberían
        # devolver la misma página completa (`next_cursor=None`): si el tope
        # no se aplicara, `fetch_limit` pediría 501 filas en vez de 201, que
        # sigue sin distinguirse por resultado con tan pocos datos -- la
        # prueba de dominio real de la constante está en
        # `tests/unit/test_catalog_queries.py:test_clamp_limit_recorta_por_encima_de_200`.
        pagina = await store.list_artists(limit=500)
    finally:
        await app_engine.dispose()

    assert len(pagina.items) == 1
    assert pagina.next_cursor is None


async def test_artista_con_discografia_ordenada_por_fecha_y_titulo(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection, "Discografía")
                sin_fecha = await _insert_album(
                    connection, artist_id, title="Sin fecha", release_date=None
                )
                mas_reciente = await _insert_album(
                    connection, artist_id, title="Más reciente", release_date=date(2022, 1, 1)
                )
                mas_antiguo = await _insert_album(
                    connection, artist_id, title="Más antiguo", release_date=date(2010, 1, 1)
                )
                # S10: sin una pista en `album_track` el artista estaría oculto.
                pista = await _insert_track(connection, artist_id, title="Pista")
                await _link_album_track(connection, mas_antiguo, pista, disc_no=1, track_no=1)
                await _link_track_artist(connection, pista, artist_id, role="primary", position=0)
    finally:
        await owner_engine.dispose()

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        detalle = await store.get_artist_with_albums(artist_id)
    finally:
        await app_engine.dispose()

    assert [album.id for album in detalle.albums] == [mas_antiguo, mas_reciente, sin_fecha]


async def test_artista_desconocido_lanza_error_de_dominio(test_db_env: Settings) -> None:
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        with pytest.raises(UnknownArtistError):
            await store.get_artist_with_albums(uuid.uuid4())
    finally:
        await app_engine.dispose()


async def test_album_con_pistas_variante_y_artistas(test_db_env: Settings) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection, "Álbum Artista")
                featured_id = await _insert_artist(connection, "Invitade")
                album_id = await _insert_album(
                    connection, artist_id, title="Álbum", release_date=date(2021, 6, 1)
                )
                pista_uno = await _insert_track(connection, artist_id, title="Pista Uno")
                pista_dos = await _insert_track(connection, artist_id, title="Pista Dos")
                await _link_album_track(connection, album_id, pista_uno, disc_no=1, track_no=1)
                await _link_album_track(connection, album_id, pista_dos, disc_no=1, track_no=2)
                await _link_track_artist(
                    connection, pista_uno, artist_id, role="primary", position=0
                )
                await _link_track_artist(
                    connection, pista_dos, artist_id, role="primary", position=0
                )
                await _link_track_artist(
                    connection, pista_dos, featured_id, role="featured", position=1
                )
    finally:
        await owner_engine.dispose()

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        detalle = await store.get_album_with_tracks(album_id)
    finally:
        await app_engine.dispose()

    assert [track.id for track in detalle.tracks] == [pista_uno, pista_dos]
    assert all(track.availability is TrackAvailability.METADATA_ONLY for track in detalle.tracks)

    segunda_pista = detalle.tracks[1]
    assert [artist.role for artist in segunda_pista.artists] == ["primary", "featured"]
    assert segunda_pista.variant.version_type == "original"


async def test_album_desconocido_lanza_error_de_dominio(test_db_env: Settings) -> None:
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        store = CatalogStore(app_engine)
        with pytest.raises(UnknownAlbumError):
            await store.get_album_with_tracks(uuid.uuid4())
    finally:
        await app_engine.dispose()
