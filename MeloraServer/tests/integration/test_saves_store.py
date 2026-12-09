"""Stores de álbumes guardados y artistas seguidos (`0027`) contra PostgreSQL real.

Se ejecutan con el rol `melora_app`, como las rutas. Es la prueba corta de los stores; la
integración HTTP completa está en `test_saves_t2.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.library import followed_artist_store as follows
from melora.library import saved_album_store as albums
from melora.platform.config import Settings
from melora.platform.pagination import encode_cursor
from tests.integration.seed_playback import motor_propietario
from tests.support.subject_digest import TEST_KEYRING


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    yield


async def _user(settings: Settings) -> uuid.UUID:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    return await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password="correcaminos-azul-42",
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )


async def _app(settings: Settings, action):
    """Ejecuta `action(connection)` como `melora_app` y hace commit."""
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                return await action(connection)
    finally:
        await engine.dispose()


async def _insert_artist(connection: AsyncConnection) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, 'Artista', 'artista', NULL, 1, :now)"
        ),
        {"id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def _insert_album(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, 'Album', 'album', :artist_id, :release_date, "
            "'album', 'standard', NULL, 1, :now)"
        ),
        {
            "id": album_id,
            "artist_id": artist_id,
            "release_date": date(2021, 6, 1),
            "now": datetime.now(timezone.utc),
        },
    )
    return album_id


async def _artists(settings: Settings, how_many: int) -> list[uuid.UUID]:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            return [await _insert_artist(connection) for _ in range(how_many)]
    finally:
        await engine.dispose()


async def _albums(settings: Settings, how_many: int) -> list[uuid.UUID]:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            return [await _insert_album(connection, artist_id) for _ in range(how_many)]
    finally:
        await engine.dispose()


async def _artist_with_albums(settings: Settings, how_many: int) -> uuid.UUID:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            for _ in range(how_many):
                await _insert_album(connection, artist_id)
            return artist_id
    finally:
        await engine.dispose()


# --- álbumes guardados -------------------------------------------------------


async def test_guardar_repetido_devuelve_la_fecha_original(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    (album,) = await _albums(test_db_env, 1)

    first = await _app(test_db_env, lambda c: albums.put_saved_album(c, user, album))
    second = await _app(test_db_env, lambda c: albums.put_saved_album(c, user, album))

    assert second == first
    assert await _app(test_db_env, lambda c: albums.count_saved_albums(c, user)) == 1
    assert await _app(test_db_env, lambda c: albums.saved_at_of_album(c, user, album)) == first


async def test_quitar_album_es_idempotente_y_solo_toca_al_propio_usuario(
    test_db_env: Settings,
) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    (album,) = await _albums(test_db_env, 1)
    await _app(test_db_env, lambda c: albums.put_saved_album(c, user, album))
    await _app(test_db_env, lambda c: albums.put_saved_album(c, other, album))

    await _app(test_db_env, lambda c: albums.delete_saved_album(c, user, album))
    await _app(test_db_env, lambda c: albums.delete_saved_album(c, user, album))

    assert await _app(test_db_env, lambda c: albums.saved_at_of_album(c, user, album)) is None
    assert await _app(test_db_env, lambda c: albums.saved_at_of_album(c, other, album)) is not None


async def test_albumes_orden_con_empate_de_fecha_y_paginacion_por_cursor(
    test_db_env: Settings,
) -> None:
    user = await _user(test_db_env)
    saved = await _albums(test_db_env, 3)

    # Una sola transaccion: `now()` es el mismo en los tres, asi que el unico
    # desempate es `album_id DESC`.
    async def save_all(connection):
        for album in saved:
            await albums.put_saved_album(connection, user, album)

    await _app(test_db_env, save_all)
    expected = sorted(saved, reverse=True)

    page = await _app(
        test_db_env, lambda c: albums.list_saved_albums(c, user, cursor=None, limit=10)
    )
    assert [item.album_id for item in page] == expected
    assert len({item.saved_at for item in page}) == 1

    collected: list[uuid.UUID] = []
    cursor = None
    for _ in range(len(saved)):
        one = await _app(
            test_db_env,
            lambda c, cursor=cursor: albums.list_saved_albums(c, user, cursor=cursor, limit=1),
        )
        assert len(one) == 1
        collected.append(one[0].album_id)
        cursor = encode_cursor(one[0].saved_at, one[0].album_id)
    assert collected == expected
    assert (
        await _app(
            test_db_env, lambda c: albums.list_saved_albums(c, user, cursor=cursor, limit=10)
        )
        == []
    )


async def test_albumes_lo_mas_reciente_va_primero_y_el_listado_es_del_usuario(
    test_db_env: Settings,
) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    older, newer, theirs = await _albums(test_db_env, 3)
    await _app(test_db_env, lambda c: albums.put_saved_album(c, user, older))
    await _app(test_db_env, lambda c: albums.put_saved_album(c, other, theirs))
    await _app(test_db_env, lambda c: albums.put_saved_album(c, user, newer))

    page = await _app(
        test_db_env, lambda c: albums.list_saved_albums(c, user, cursor=None, limit=10)
    )

    assert [item.album_id for item in page] == [newer, older]
    assert await _app(test_db_env, lambda c: albums.count_saved_albums(c, other)) == 1


# --- artistas seguidos -------------------------------------------------------


async def test_seguir_repetido_devuelve_la_fecha_original(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    (artist,) = await _artists(test_db_env, 1)

    first = await _app(test_db_env, lambda c: follows.put_follow(c, user, artist))
    second = await _app(test_db_env, lambda c: follows.put_follow(c, user, artist))

    assert second == first
    assert await _app(test_db_env, lambda c: follows.count_followed_artists(c, user)) == 1
    assert await _app(test_db_env, lambda c: follows.followed_at_of_artist(c, user, artist)) == first


async def test_dejar_de_seguir_es_idempotente_y_solo_toca_al_propio_usuario(
    test_db_env: Settings,
) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    (artist,) = await _artists(test_db_env, 1)
    await _app(test_db_env, lambda c: follows.put_follow(c, user, artist))
    await _app(test_db_env, lambda c: follows.put_follow(c, other, artist))

    await _app(test_db_env, lambda c: follows.delete_follow(c, user, artist))
    await _app(test_db_env, lambda c: follows.delete_follow(c, user, artist))

    assert await _app(test_db_env, lambda c: follows.followed_at_of_artist(c, user, artist)) is None
    assert (
        await _app(test_db_env, lambda c: follows.followed_at_of_artist(c, other, artist))
        is not None
    )


async def test_artistas_orden_con_empate_de_fecha_y_paginacion_por_cursor(
    test_db_env: Settings,
) -> None:
    user = await _user(test_db_env)
    followed = await _artists(test_db_env, 3)

    async def follow_all(connection):
        for artist in followed:
            await follows.put_follow(connection, user, artist)

    await _app(test_db_env, follow_all)
    expected = sorted(followed, reverse=True)

    page = await _app(
        test_db_env, lambda c: follows.list_followed_artists(c, user, cursor=None, limit=10)
    )
    assert [item.artist_id for item in page] == expected
    assert len({item.followed_at for item in page}) == 1

    collected: list[uuid.UUID] = []
    cursor = None
    for _ in range(len(followed)):
        one = await _app(
            test_db_env,
            lambda c, cursor=cursor: follows.list_followed_artists(
                c, user, cursor=cursor, limit=1
            ),
        )
        assert len(one) == 1
        collected.append(one[0].artist_id)
        cursor = encode_cursor(one[0].followed_at, one[0].artist_id)
    assert collected == expected
    assert (
        await _app(
            test_db_env,
            lambda c: follows.list_followed_artists(c, user, cursor=cursor, limit=10),
        )
        == []
    )


async def test_album_count_cuenta_los_albumes_del_artista_principal(
    test_db_env: Settings,
) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    three = await _artist_with_albums(test_db_env, 3)
    one = await _artist_with_albums(test_db_env, 1)
    none = (await _artists(test_db_env, 1))[0]
    unfollowed = await _artist_with_albums(test_db_env, 5)  # sus albumes no suman a nadie
    for artist in (three, one, none):
        await _app(test_db_env, lambda c, artist=artist: follows.put_follow(c, user, artist))
    await _app(test_db_env, lambda c: follows.put_follow(c, other, unfollowed))

    page = await _app(
        test_db_env, lambda c: follows.list_followed_artists(c, user, cursor=None, limit=10)
    )

    assert {item.artist_id: item.album_count for item in page} == {three: 3, one: 1, none: 0}
    assert await _app(test_db_env, lambda c: follows.count_followed_artists(c, other)) == 1


async def test_album_count_tambien_sale_en_la_pagina_tras_el_cursor(
    test_db_env: Settings,
) -> None:
    user = await _user(test_db_env)
    artists = [await _artist_with_albums(test_db_env, n) for n in (2, 4)]

    async def follow_all(connection):
        for artist in artists:
            await follows.put_follow(connection, user, artist)

    await _app(test_db_env, follow_all)
    first = (
        await _app(
            test_db_env,
            lambda c: follows.list_followed_artists(c, user, cursor=None, limit=1),
        )
    )[0]
    cursor = encode_cursor(first.followed_at, first.artist_id)

    (second,) = await _app(
        test_db_env,
        lambda c: follows.list_followed_artists(c, user, cursor=cursor, limit=1),
    )

    expected_count = {artists[0]: 2, artists[1]: 4}
    assert first.album_count == expected_count[first.artist_id]
    assert second.album_count == expected_count[second.artist_id]
    assert second.artist_id != first.artist_id
