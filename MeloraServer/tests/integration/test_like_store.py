"""Store de likes (M10 S3, `0027`) contra PostgreSQL real, con el rol `melora_app`.

Es la prueba corta de S3; la integración completa del milestone es T1.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.library import like_store as store
from melora.library import playlist_store
from melora.platform.config import Settings
from melora.platform.pagination import encode_cursor
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.seed_playback import insertar_pista, motor_propietario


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


async def _tracks(settings: Settings, how_many: int) -> list[uuid.UUID]:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            return [await insertar_pista(connection) for _ in range(how_many)]
    finally:
        await engine.dispose()


async def test_put_repetido_devuelve_la_fecha_original(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    (track,) = await _tracks(test_db_env, 1)

    first = await _app(test_db_env, lambda c: store.put_like(c, user, track))
    second = await _app(test_db_env, lambda c: store.put_like(c, user, track))

    assert first[1] is True
    assert second == (first[0], False)
    assert await _app(test_db_env, lambda c: store.count_liked_tracks(c, user)) == 1


async def test_delete_es_idempotente_y_solo_toca_al_propio_usuario(test_db_env: Settings) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    (track,) = await _tracks(test_db_env, 1)
    await _app(test_db_env, lambda c: store.put_like(c, user, track))
    await _app(test_db_env, lambda c: store.put_like(c, other, track))

    assert await _app(test_db_env, lambda c: store.delete_like(c, user, track)) is True
    assert await _app(test_db_env, lambda c: store.delete_like(c, user, track)) is False

    assert await _app(test_db_env, lambda c: store.liked_among(c, user, [track])) == frozenset()
    assert await _app(test_db_env, lambda c: store.liked_among(c, other, [track])) == {track}


async def test_orden_con_empate_de_fecha_y_paginacion_por_cursor(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    tracks = await _tracks(test_db_env, 3)

    # Una sola transaccion: `now()` es el mismo en los tres, asi que el unico
    # desempate es `track_id DESC`.
    async def like_all(connection):
        for track in tracks:
            await store.put_like(connection, user, track)

    await _app(test_db_env, like_all)
    expected = sorted(tracks, reverse=True)

    page = await _app(
        test_db_env, lambda c: store.list_liked_tracks(c, user, cursor=None, limit=10)
    )
    assert [item.track_id for item in page] == expected
    assert len({item.liked_at for item in page}) == 1

    collected: list[uuid.UUID] = []
    cursor = None
    for _ in range(len(tracks)):
        one = await _app(
            test_db_env, lambda c, cursor=cursor: store.list_liked_tracks(c, user, cursor=cursor, limit=1)
        )
        assert len(one) == 1
        collected.append(one[0].track_id)
        cursor = encode_cursor(one[0].liked_at, one[0].track_id)
    assert collected == expected
    assert await _app(
        test_db_env, lambda c: store.list_liked_tracks(c, user, cursor=cursor, limit=10)
    ) == []


async def test_el_listado_es_solo_del_usuario(test_db_env: Settings) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    mine, theirs = await _tracks(test_db_env, 2)
    await _app(test_db_env, lambda c: store.put_like(c, user, mine))
    await _app(test_db_env, lambda c: store.put_like(c, other, theirs))

    page = await _app(
        test_db_env, lambda c: store.list_liked_tracks(c, user, cursor=None, limit=10)
    )

    assert [item.track_id for item in page] == [mine]


async def test_user_state_in_library_por_playlist_viva_y_no_por_borrada(
    test_db_env: Settings,
) -> None:
    user, other = await _user(test_db_env), await _user(test_db_env)
    liked, in_live, in_deleted, bare, in_other_user = await _tracks(test_db_env, 5)
    liked_at, _ = await _app(test_db_env, lambda c: store.put_like(c, user, liked))

    live = await _app(
        test_db_env, lambda c: playlist_store.create_playlist(c, user, "Viva", None, in_live)
    )
    gone = await _app(
        test_db_env, lambda c: playlist_store.create_playlist(c, user, "Borrada", None, in_deleted)
    )
    await _app(test_db_env, lambda c: playlist_store.delete_playlist(c, user, gone.playlist.id))
    await _app(
        test_db_env, lambda c: playlist_store.create_playlist(c, other, "Ajena", None, in_other_user)
    )
    assert live.playlist is not None

    ids = [liked, in_live, in_deleted, bare, in_other_user]
    states = await _app(test_db_env, lambda c: store.load_user_states(c, user, ids))

    assert states == {
        liked: store.TrackUserState(is_liked=True, added_at=liked_at, in_library=True),
        in_live: store.TrackUserState(is_liked=False, added_at=None, in_library=True),
        in_deleted: store.TrackUserState(is_liked=False, added_at=None, in_library=False),
        bare: store.TrackUserState(is_liked=False, added_at=None, in_library=False),
        in_other_user: store.TrackUserState(is_liked=False, added_at=None, in_library=False),
    }
