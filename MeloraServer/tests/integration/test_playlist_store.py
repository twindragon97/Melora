"""Store de playlists (M9 S2, `0024`) contra PostgreSQL real.

Todo con el rol de la aplicación (`melora_app`); las pistas se siembran con el
rol dueño. Cada acción corre en su propia transacción con commit, como lo hará
el servicio.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_deletion import delete_user
from melora.identity.user_provisioning import NewUser, create_user
from melora.library import playlist_store as store
from melora.library.models import PlaylistChanges, WriteStatus
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.integration.seed_playback import insertar_pista, motor_propietario

_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    yield


async def _user(settings: Settings, nombre: str | None = None) -> uuid.UUID:
    nombre = nombre or f"user-{uuid.uuid4().hex[:12]}"
    return await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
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


async def _create(settings, user, name="Mi lista", track=None, **kwargs):
    return await _app(
        settings, lambda c: store.create_playlist(c, user, name, None, track, **kwargs)
    )


async def _add(settings, user, playlist, track, *, dup=False, rev=None):
    return await _app(
        settings,
        lambda c: store.add_item(
            c, user, playlist, track, allow_duplicate=dup, expected_revision=rev
        ),
    )


async def _get(settings, user, playlist):
    return await _app(settings, lambda c: store.get_playlist(c, user, playlist))


async def _list(settings, user):
    return await _app(settings, lambda c: store.list_playlists(c, user))


async def _remove(settings, user, playlist, item, rev=None):
    return await _app(
        settings,
        lambda c: store.remove_item(c, user, playlist, item, expected_revision=rev),
    )


async def _move(settings, user, playlist, item, to, rev):
    return await _app(
        settings,
        lambda c: store.move_item(c, user, playlist, item, to, expected_revision=rev),
    )


async def _update(settings, user, playlist, changes, rev=None):
    return await _app(
        settings, lambda c: store.update_playlist(c, user, playlist, changes, rev)
    )


async def _delete(settings, user, playlist):
    return await _app(settings, lambda c: store.delete_playlist(c, user, playlist))


async def _order(settings, user, playlist) -> list[uuid.UUID]:
    detail = await _get(settings, user, playlist)
    assert [i.position for i in detail.items] == list(range(len(detail.items)))
    return [i.track_id for i in detail.items]


async def _revision(settings, user, playlist) -> int:
    return (await _get(settings, user, playlist)).summary.revision


async def _filled(settings, count=3):
    """Usuario, playlist con `count` pistas distintas, y esas pistas en orden."""
    user = await _user(settings)
    tracks = await _tracks(settings, count)
    playlist = (await _create(settings, user)).playlist.id
    for track in tracks:
        assert (await _add(settings, user, playlist, track)).status is WriteStatus.OK
    return user, playlist, tracks


async def test_crear_sin_pista_y_con_pista(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    (track,) = await _tracks(test_db_env, 1)
    vacia = await _create(test_db_env, user, "Vacía")
    assert vacia.status is WriteStatus.OK and vacia.item_id is None
    assert vacia.playlist.track_count == 0 and vacia.revision == vacia.playlist.revision

    con_pista = await _create(test_db_env, user, "Con pista", track)
    assert con_pista.status is WriteStatus.OK and con_pista.position == 0
    assert con_pista.playlist.track_count == 1
    assert await _order(test_db_env, user, con_pista.playlist.id) == [track]


async def test_crear_con_pista_inexistente_no_escribe_nada(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    outcome = await _create(test_db_env, user, "X", uuid.uuid4())
    assert outcome.status is WriteStatus.UNKNOWN_TRACK
    assert await _list(test_db_env, user) == []


async def test_listar_solo_vivas_y_orden_por_updated_at_desc(test_db_env: Settings) -> None:
    user, otro = await _user(test_db_env), await _user(test_db_env)
    a = (await _create(test_db_env, user, "A")).playlist.id
    b = (await _create(test_db_env, user, "B")).playlist.id
    c = (await _create(test_db_env, user, "C")).playlist.id
    await _create(test_db_env, otro, "Ajena")
    assert [p.id for p in await _list(test_db_env, user)] == [c, b, a]

    # Tocar A la sube al principio; borrar B la quita.
    await _update(test_db_env, user, a, PlaylistChanges(name="A2"))
    await _delete(test_db_env, user, b)
    listed = await _list(test_db_env, user)
    assert [p.id for p in listed] == [a, c]
    assert listed[0].name == "A2"


async def test_anadir_al_final_y_duplicados(test_db_env: Settings) -> None:
    user, playlist, tracks = await _filled(test_db_env, 2)
    assert await _order(test_db_env, user, playlist) == tracks
    before = await _revision(test_db_env, user, playlist)

    repeated = await _add(test_db_env, user, playlist, tracks[0])
    assert repeated.status is WriteStatus.ALREADY_PRESENT
    detail = await _get(test_db_env, user, playlist)
    assert len(detail.items) == 2 and detail.summary.revision == before

    allowed = await _add(test_db_env, user, playlist, tracks[0], dup=True)
    assert allowed.status is WriteStatus.OK and allowed.position == 2
    assert await _order(test_db_env, user, playlist) == [*tracks, tracks[0]]


async def test_anadir_pista_inexistente(test_db_env: Settings) -> None:
    user, playlist, _ = await _filled(test_db_env, 1)
    outcome = await _add(test_db_env, user, playlist, uuid.uuid4())
    assert outcome.status is WriteStatus.UNKNOWN_TRACK
    assert len(await _order(test_db_env, user, playlist)) == 1


async def test_quitar_cierra_el_hueco(test_db_env: Settings) -> None:
    user, playlist, tracks = await _filled(test_db_env, 4)
    detail = await _get(test_db_env, user, playlist)
    item = detail.items[1].item_id
    outcome = await _remove(test_db_env, user, playlist, item)
    assert outcome.status is WriteStatus.OK and outcome.revision > detail.summary.revision
    assert await _order(test_db_env, user, playlist) == [tracks[0], tracks[2], tracks[3]]

    # Idempotente: quitarlo otra vez no escribe ni sube la revisión.
    again = await _remove(test_db_env, user, playlist, item)
    assert again.status is WriteStatus.OK and again.revision == outcome.revision


async def test_mover_hacia_arriba_y_hacia_abajo(test_db_env: Settings) -> None:
    user, playlist, t = await _filled(test_db_env, 4)

    async def move(item_index: int, to: int):
        detail = await _get(test_db_env, user, playlist)
        return await _move(
            test_db_env, user, playlist, detail.items[item_index].item_id, to,
            detail.summary.revision,
        )

    out = await move(3, 1)  # arriba
    assert out.status is WriteStatus.OK and out.position == 1
    assert await _order(test_db_env, user, playlist) == [t[0], t[3], t[1], t[2]]
    await move(0, 3)  # abajo
    assert await _order(test_db_env, user, playlist) == [t[3], t[1], t[2], t[0]]
    await move(1, 2)  # vecino
    assert await _order(test_db_env, user, playlist) == [t[3], t[2], t[1], t[0]]


async def test_mover_fuera_de_rango_y_a_la_misma_posicion(test_db_env: Settings) -> None:
    user, playlist, _ = await _filled(test_db_env, 3)
    detail = await _get(test_db_env, user, playlist)
    item = detail.items[0].item_id
    revision = detail.summary.revision
    for bad in (-1, 3, 99):
        out = await _move(test_db_env, user, playlist, item, bad, revision)
        assert out.status is WriteStatus.INDEX_OUT_OF_RANGE
    same = await _move(test_db_env, user, playlist, item, 0, revision)
    assert same.status is WriteStatus.OK and same.revision == revision
    ghost = await _move(test_db_env, user, playlist, uuid.uuid4(), 1, revision)
    assert ghost.status is WriteStatus.ITEM_NOT_FOUND
    assert await _revision(test_db_env, user, playlist) == revision


async def test_revision_obsoleta_no_escribe(test_db_env: Settings) -> None:
    user, playlist, tracks = await _filled(test_db_env, 2)
    detail = await _get(test_db_env, user, playlist)
    current = detail.summary.revision
    stale = current - 1
    extra = (await _tracks(test_db_env, 1))[0]
    item = detail.items[0].item_id

    results = [
        await _add(test_db_env, user, playlist, extra, rev=stale),
        await _remove(test_db_env, user, playlist, item, stale),
        await _move(test_db_env, user, playlist, item, 1, stale),
        await _update(test_db_env, user, playlist, PlaylistChanges(name="Nuevo"), stale),
    ]
    for outcome in results:
        assert outcome.status is WriteStatus.REVISION_CONFLICT and outcome.revision == current
    after = await _get(test_db_env, user, playlist)
    assert after.summary.revision == current and after.summary.name == "Mi lista"
    assert await _order(test_db_env, user, playlist) == tracks


async def test_cada_mutacion_sube_la_revision(test_db_env: Settings) -> None:
    user, playlist, _ = await _filled(test_db_env, 2)
    extra = (await _tracks(test_db_env, 1))[0]
    seen = [await _revision(test_db_env, user, playlist)]

    await _add(test_db_env, user, playlist, extra)
    seen.append(await _revision(test_db_env, user, playlist))
    detail = await _get(test_db_env, user, playlist)
    await _move(test_db_env, user, playlist, detail.items[0].item_id, 2, seen[-1])
    seen.append(await _revision(test_db_env, user, playlist))
    await _update(
        test_db_env, user, playlist, PlaylistChanges(description="d", changes_description=True)
    )
    seen.append(await _revision(test_db_env, user, playlist))
    await _remove(test_db_env, user, playlist, detail.items[1].item_id)
    seen.append(await _revision(test_db_env, user, playlist))
    assert seen == sorted(set(seen)) and len(seen) == 5


async def test_borrado_blando(test_db_env: Settings) -> None:
    user, playlist, tracks = await _filled(test_db_env, 1)
    item = (await _get(test_db_env, user, playlist)).items[0].item_id
    assert (await _delete(test_db_env, user, playlist)).status is WriteStatus.OK
    assert await _get(test_db_env, user, playlist) is None
    assert await _list(test_db_env, user) == []
    mutations = [
        await _delete(test_db_env, user, playlist),
        await _update(test_db_env, user, playlist, PlaylistChanges(name="x")),
        await _add(test_db_env, user, playlist, tracks[0], dup=True),
        await _remove(test_db_env, user, playlist, item),
        await _move(test_db_env, user, playlist, item, 0, 1),
    ]
    assert [m.status for m in mutations] == [WriteStatus.NOT_FOUND] * 5


async def test_otro_usuario_ve_not_found_en_todo(test_db_env: Settings) -> None:
    owner, playlist, tracks = await _filled(test_db_env, 2)
    intruder = await _user(test_db_env)
    item = (await _get(test_db_env, owner, playlist)).items[0].item_id

    assert await _get(test_db_env, intruder, playlist) is None
    assert await _list(test_db_env, intruder) == []
    mutations = [
        await _delete(test_db_env, intruder, playlist),
        await _update(test_db_env, intruder, playlist, PlaylistChanges(name="x")),
        await _add(test_db_env, intruder, playlist, tracks[0], dup=True),
        await _remove(test_db_env, intruder, playlist, item),
        await _move(test_db_env, intruder, playlist, item, 1, 1),
    ]
    assert [m.status for m in mutations] == [WriteStatus.NOT_FOUND] * 5
    assert await _order(test_db_env, owner, playlist) == tracks
    assert (await _get(test_db_env, owner, playlist)).summary.name == "Mi lista"


async def test_dos_add_item_concurrentes_dan_posiciones_densas(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    tracks = await _tracks(test_db_env, 6)
    playlist = (await _create(test_db_env, user)).playlist.id
    results = await asyncio.gather(*(_add(test_db_env, user, playlist, t) for t in tracks))
    assert all(r.status is WriteStatus.OK for r in results)
    assert sorted(r.position for r in results) == list(range(6))
    assert sorted(await _order(test_db_env, user, playlist)) == sorted(tracks)
    assert await _revision(test_db_env, user, playlist) == 1 + 6


async def test_el_tope_de_playlists_resiste_altas_concurrentes(test_db_env: Settings) -> None:
    user = await _user(test_db_env)
    results = await asyncio.gather(
        *(_create(test_db_env, user, f"P{i}", max_playlists=3) for i in range(8))
    )
    statuses = [r.status for r in results]
    assert statuses.count(WriteStatus.OK) == 3
    assert statuses.count(WriteStatus.LIMIT_REACHED) == 5
    assert len(await _list(test_db_env, user)) == 3


async def test_borrar_el_usuario_se_lleva_sus_playlists_e_items(test_db_env: Settings) -> None:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    ana = await _user(test_db_env, nombre)
    beto = await _user(test_db_env)
    tracks = await _tracks(test_db_env, 2)
    ids = {}
    for user in (ana, beto):
        playlist = (await _create(test_db_env, user, "L", tracks[0])).playlist.id
        await _add(test_db_env, user, playlist, tracks[1])
        ids[user] = playlist

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM keyring_check"))
        await delete_user(
            test_db_env, Keyring(active_version=1, keys_by_version={1: os.urandom(32)}), nombre
        )
        async with engine.connect() as connection:
            lists = (await connection.execute(text("SELECT id FROM playlist"))).scalars().all()
            items = (
                await connection.execute(text("SELECT DISTINCT playlist_id FROM playlist_item"))
            ).scalars().all()
    finally:
        await engine.dispose()
    assert ids[beto] in lists and ids[ana] not in lists
    assert ids[beto] in items and ids[ana] not in items


async def test_alta_con_el_bloqueo_de_altas_tomado_falla_por_timeout_y_no_cuelga(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clave 7: con el lock del usuario en manos de otra transacción, la alta
    sale por `lock_timeout` como `DatabaseUnavailableError` (503 en la ruta)."""
    from melora.data.advisory_lock import PLAYLIST_CREATE_LOCK_CLASSID
    from melora.platform.errors import DatabaseUnavailableError

    monkeypatch.setattr(store, "_CREATE_LOCK_TIMEOUT_MS", 300)
    user = await _user(test_db_env)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as holder:
            async with holder.begin():
                await holder.execute(
                    text("SELECT pg_advisory_xact_lock(:classid, :objid)"),
                    {
                        "classid": PLAYLIST_CREATE_LOCK_CLASSID,
                        "objid": store._create_lock_objid(user),
                    },
                )
                with pytest.raises(DatabaseUnavailableError):
                    await asyncio.wait_for(_create(test_db_env, user), timeout=10)
    finally:
        await engine.dispose()
    assert (await _create(test_db_env, user)).status is WriteStatus.OK


async def test_leer_el_detalle_espera_a_un_escritor_en_curso(test_db_env: Settings) -> None:
    """`FOR SHARE`: la lectura no se cuela entre la revisión y los ítems de un
    escritor que aún no ha confirmado; espera (aquí, hasta `lock_timeout`)."""
    from sqlalchemy.exc import DBAPIError

    user, playlist, _ = await _filled(test_db_env, 1)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as writer:
            async with writer.begin():
                assert await store._lock(writer, user, playlist) is not None
                with pytest.raises(DBAPIError):
                    await asyncio.wait_for(
                        _app(
                            test_db_env,
                            _read_with_short_lock_timeout(user, playlist),
                        ),
                        timeout=10,
                    )
    finally:
        await engine.dispose()
    assert (await _get(test_db_env, user, playlist)) is not None


def _read_with_short_lock_timeout(user, playlist):
    async def action(connection):
        await connection.execute(text("SET LOCAL lock_timeout = '300ms'"))
        return await store.get_playlist(connection, user, playlist)

    return action
