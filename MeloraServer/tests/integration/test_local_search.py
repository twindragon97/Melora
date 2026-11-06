"""Búsqueda local (M7 S11/S12, ADR-0020 §3) contra PostgreSQL real.

Se prueba la **búsqueda**: acentos, prefijos, quién sale en «On your server»
(D-150), el orden y los artistas visibles. La visibilidad de artistas en
Catalogue y el 404 ya los cubre `test_artist_visibility.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_v1
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.local_catalog_search import (
    search_local_albums,
    search_local_artists,
)
from melora.interfaces.http.local_track_search import search_local_tracks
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


async def _user(settings: Settings) -> uuid.UUID:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    return await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )


async def _artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :n, NULL, 1, :now)"
        ),
        {
            "id": artist_id,
            "name": name,
            "n": normalize_v1(name),
            "now": datetime.now(timezone.utc),
        },
    )
    return artist_id


async def _track(
    connection: AsyncConnection,
    primary_artist_id: uuid.UUID,
    *,
    title: str,
    track_id: uuid.UUID | None = None,
    merged_into_id: uuid.UUID | None = None,
    credit: bool = True,
) -> uuid.UUID:
    track_id = track_id or uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :n, :a, 200000, NULL, 'original', 'explicit', '', "
            "NULL, true, :vk, 1, :merged, :now)"
        ),
        {
            "id": track_id,
            "title": title,
            "n": normalize_v1(title),
            "a": primary_artist_id,
            "vk": uuid.uuid4().hex,
            "merged": merged_into_id,
            "now": datetime.now(timezone.utc),
        },
    )
    if credit:
        await connection.execute(
            text(
                "INSERT INTO track_artist (track_id, artist_id, role, position) "
                "VALUES (:t, :a, 'primary', 0)"
            ),
            {"t": track_id, "a": primary_artist_id},
        )
    return track_id


async def _credit_featured(
    connection: AsyncConnection, track_id: uuid.UUID, artist_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:t, :a, 'featured', 1)"
        ),
        {"t": track_id, "a": artist_id},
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
        {
            "id": asset_id,
            "sha": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
            "state": state,
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:t, :a, true, 'auto', :now)"
        ),
        {"t": track_id, "a": asset_id, "now": datetime.now(timezone.utc)},
    )


async def _album(
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    title: str,
    *,
    track_id: uuid.UUID | None = None,
) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, :t, :n, :a, NULL, 'album', 'standard', NULL, 1, :now)"
        ),
        {
            "id": album_id,
            "t": title,
            "n": normalize_v1(title),
            "a": artist_id,
            "now": datetime.now(timezone.utc),
        },
    )
    if track_id is not None:
        await connection.execute(
            text(
                "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                "VALUES (:al, :t, 1, 1)"
            ),
            {"al": album_id, "t": track_id},
        )
    return album_id


async def _live_request(
    connection: AsyncConnection, track_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
            "VALUES (:id, :t, :vk, 'downloading')"
        ),
        {"id": job_id, "t": track_id, "vk": uuid.uuid4().hex},
    )
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
            "VALUES (:id, :j, :u, 'play_confirm', 'active')"
        ),
        {"id": uuid.uuid4(), "j": job_id, "u": user_id},
    )


async def _recording(connection: AsyncConnection, track_id: uuid.UUID) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_recording (id, track_id, video_id, confidence) "
            "VALUES (:id, :t, 'video-id', 'asserted')"
        ),
        {"id": uuid.uuid4(), "t": track_id},
    )


async def _seed(settings: Settings, fill) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await fill(connection)
    finally:
        await engine.dispose()


async def _tracks(settings: Settings, user_id: uuid.UUID, query: str) -> list:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await search_local_tracks(
                connection, user_id=user_id, query=query, limit=20
            )
    finally:
        await engine.dispose()


async def _artists(settings: Settings, query: str) -> list:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await search_local_artists(connection, query=query, limit=20)
    finally:
        await engine.dispose()


async def _albums(settings: Settings, query: str) -> list:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await search_local_albums(connection, query=query, limit=20)
    finally:
        await engine.dispose()


async def test_acentos_y_mayusculas_no_impiden_encontrar_pistas_ni_artistas(
    test_db_env: Settings,
) -> None:
    usuario = await _user(test_db_env)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Beyoncé")
        ids["artista"] = artista
        ids["corto"] = await _artist(connection, "Sébé")
        corta = await _track(connection, ids["corto"], title="Pista Corta")
        await _asset(connection, corta, state="available")
        ids["pista"] = await _track(connection, artista, title="Álbum de Prueba")
        await _asset(connection, ids["pista"], state="available")

    await _seed(test_db_env, fill)

    for consulta in ("album", "ÁLBUM"):
        hits = await _tracks(test_db_env, usuario, consulta)
        assert [hit.track_id for hit in hits] == [ids["pista"]], consulta
    artistas = await _artists(test_db_env, "beyonce")
    assert [hit.id for hit in artistas] == [ids["artista"]]
    # Nombre corto: sin quitar el acento de los dos lados no llega al umbral.
    corto = await _artists(test_db_env, "sebe")
    assert [hit.id for hit in corto] == [ids["corto"]]


async def test_un_prefijo_al_teclear_encuentra_la_pista(test_db_env: Settings) -> None:
    usuario = await _user(test_db_env)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "AC/DC")
        ids["pista"] = await _track(connection, artista, title="Thunderstruck")
        await _asset(connection, ids["pista"], state="available")

    await _seed(test_db_env, fill)

    hits = await _tracks(test_db_env, usuario, "thu")

    assert [hit.track_id for hit in hits] == [ids["pista"]]


async def test_descargando_ajeno_no_sale_pero_con_solicitud_propia_si(
    test_db_env: Settings,
) -> None:
    yo = await _user(test_db_env)
    otro = await _user(test_db_env)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["ajena"] = await _track(connection, artista, title="Cancion Zafiro Ajena")
        await _asset(connection, ids["ajena"], state="downloading")
        await _live_request(connection, ids["ajena"], otro)
        ids["propia"] = await _track(connection, artista, title="Cancion Zafiro Propia")
        await _asset(connection, ids["propia"], state="downloading")
        await _live_request(connection, ids["propia"], yo)

    await _seed(test_db_env, fill)

    hits = await _tracks(test_db_env, yo, "zafiro")

    assert [hit.track_id for hit in hits] == [ids["propia"]]


async def test_una_pista_ajena_sin_audio_no_sale_en_local(test_db_env: Settings) -> None:
    yo = await _user(test_db_env)

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        pista = await _track(connection, artista, title="Cancion Turquesa")
        await _recording(connection, pista)

    await _seed(test_db_env, fill)

    assert await _tracks(test_db_env, yo, "turquesa") == []


async def test_el_orden_es_solo_por_relevancia_y_el_empate_se_rompe_por_id(
    test_db_env: Settings,
) -> None:
    yo = await _user(test_db_env)
    primero_id, segundo_id = sorted((uuid.uuid4(), uuid.uuid4()))
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        # La más parecida a «thunder» es la más antigua; la menos parecida se
        # inserta después y por eso es más reciente: el orden no puede ser por fecha.
        ids["exacta"] = await _track(connection, artista, title="Thunder")
        await _asset(connection, ids["exacta"], state="available")
        ids["larga"] = await _track(connection, artista, title="Thunderstruck")
        await _asset(connection, ids["larga"], state="available")
        # Empate de puntuación: mismo título, ids fijados. Se insertan al revés.
        for pista_id in (segundo_id, primero_id):
            await _track(connection, artista, title="Thunderbolt", track_id=pista_id)
            await _asset(connection, pista_id, state="available")

    await _seed(test_db_env, fill)

    hits = await _tracks(test_db_env, yo, "thunder")

    assert hits[0].track_id == ids["exacta"]
    assert hits[0].similarity > hits[-1].similarity
    assert [hit.track_id for hit in hits if hit.track_id in (primero_id, segundo_id)] == [
        primero_id,
        segundo_id,
    ]
    tie = [hit for hit in hits if hit.track_id in (primero_id, segundo_id)]
    assert tie[0].similarity == tie[1].similarity
    assert {hit.track_id for hit in hits} == {
        ids["exacta"],
        ids["larga"],
        primero_id,
        segundo_id,
    }
    similitudes = [hit.similarity for hit in hits]
    assert similitudes == sorted(similitudes, reverse=True)


async def test_la_busqueda_de_artistas_solo_devuelve_los_visibles(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        sin_nada = await _artist(connection, "Quasar Sin Nada")
        await _track(connection, sin_nada, title="x")
        descargando = await _artist(connection, "Quasar Descargando")
        pista = await _track(connection, descargando, title="y")
        await _asset(connection, pista, state="downloading")
        con_audio = await _artist(connection, "Quasar Con Audio")
        ids["con_audio"] = con_audio
        pista = await _track(connection, con_audio, title="z")
        await _asset(connection, pista, state="available")
        principal = await _artist(connection, "Principal Aparte")
        invitado = await _artist(connection, "Quasar Invitado")
        ids["invitado"] = invitado
        pista = await _track(connection, principal, title="w")
        await _credit_featured(connection, pista, invitado)
        await _album(connection, principal, "Disco", track_id=pista)

    await _seed(test_db_env, fill)

    hits = await _artists(test_db_env, "quasar")

    assert {hit.id for hit in hits} == {ids["con_audio"], ids["invitado"]}


async def test_un_album_se_encuentra_por_su_titulo_sin_acentos(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["album"] = await _album(connection, artista, "Más Allá")
        await _album(connection, artista, "Otro Disco Distinto")

    await _seed(test_db_env, fill)

    hits = await _albums(test_db_env, "mas alla")

    assert [hit.id for hit in hits] == [ids["album"]]
    assert hits[0].title == "Más Allá"


async def test_una_pista_fusionada_no_sale(test_db_env: Settings) -> None:
    yo = await _user(test_db_env)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["destino"] = await _track(connection, artista, title="Cancion Magenta")
        await _asset(connection, ids["destino"], state="available")
        fusionada = await _track(
            connection,
            artista,
            title="Cancion Magenta",
            merged_into_id=ids["destino"],
            credit=False,
        )
        await _asset(connection, fusionada, state="available")

    await _seed(test_db_env, fill)

    hits = await _tracks(test_db_env, yo, "magenta")

    assert [hit.track_id for hit in hits] == [ids["destino"]]
