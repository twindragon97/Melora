"""M24d S5: los escritores de datos privados resuelven la pista viva **con bloqueo** (spec m24d §4.6).

La prueba que importa es `test_like_concurrente_con_un_merge_cae_en_la_superviviente`: un `SELECT` normal no
espera al `FOR UPDATE` del merge, y el like caía sobre A sin ningún error. El resto mide, por escritor, que con A
ya fusionada el dato queda en B, y que sin fusión nada cambia.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.lastfm.love_enqueue import enqueue_love
from melora.lastfm.loved_like_writer import LikeWriteResult, LovedLikeWriter
from melora.library.like_store import delete_like, put_like
from melora.library.playlist_import_service import PlaylistImportService
from melora.library.playlist_store import add_item, create_playlist
from melora.matching import store as matching_store
from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (fixture `actor`)
    _CALL_SQL,
    _owner,
    _owner_rows,
    _track,
    _write_audit,
    actor,
)
from tests.integration.test_playlist_import_choice_smoke import (  # noqa: F401  (fixtures)
    _import,
    _migrated,
    _Provider,
    _resolution_of,
    _result,
    _source,
    _spotify_id,
    _track as _imported_track,
    _url,
    _user,
    world,
)
from tests.integration.test_user_deletion import _insert_user

_PREFIX = "s5b"  # el de `test_playlist_import_choice_smoke`: `_source()` genera referencias con ese prefijo
_LOVED_AT = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
async def _clean(world):
    yield
    async with world.engine.begin() as connection:
        params = {"u": world.user_ids}
        refs = f"(SELECT id FROM match_resolution WHERE source_reference LIKE 'spotify:track:{_PREFIX}%')"
        for sql in (
            "DELETE FROM track_like WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_love_queue WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_love_sent WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_loved_item WHERE user_id = ANY(:u)",
            "DELETE FROM personalization_signal WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_loved_sync WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_link WHERE user_id = ANY(:u)",
            f"DELETE FROM playlist_item WHERE resolution_id IN {refs}",
            "DELETE FROM playlist_item WHERE playlist_id IN (SELECT id FROM playlist WHERE user_id = ANY(:u))",
            f"DELETE FROM match_candidate WHERE resolution_id IN {refs}",
            f"DELETE FROM match_resolution WHERE source_reference LIKE 'spotify:track:{_PREFIX}%'",
        ):
            await connection.execute(text(sql), params if ":u" in sql else {})


async def _fuse(world, absorbed: uuid.UUID, survivor: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :b WHERE id = :a"), {"a": absorbed, "b": survivor}
        )


async def _two_tracks(world, *, fused: bool) -> tuple[uuid.UUID, uuid.UUID]:
    absorbed, survivor = await world.track(), await world.track()
    if fused:
        await _fuse(world, absorbed, survivor)
    return absorbed, survivor


async def _link(world, user: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :k, :c, 1, 'linked')"
            ),
            {"u": user, "n": f"S5{user.hex[:8]}", "k": f"s5{user.hex[:8]}", "c": b"\x01sk"},
        )


async def _scalars(world, sql: str, **params) -> list:
    async with world.engine.connect() as connection:
        return [row[0] for row in await connection.execute(text(sql), params)]


# --- 2. Por escritor: con A ya fusionada, el dato queda en B -------------------------------------------------


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_1_put_like(test_db_env: Settings, world, fused: bool) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    engine = create_app_engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await put_like(connection, user, absorbed)
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    assert await _scalars(world, "SELECT track_id FROM track_like WHERE user_id = :u", u=user) == [expected]


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_2_like_de_una_loved(test_db_env: Settings, world, fused: bool) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    await _link(world, user)
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                "normalizer_version, resolution_class, resolution_state, track_id, loved_at) "
                "VALUES (:u, 'artist', 'song', 'Artist', 'Song', 1, 'loved_bulk', 'resolved', :t, :at)"
            ),
            {"u": user, "t": absorbed, "at": _LOVED_AT},
        )
        await connection.execute(
            text(
                "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                "artist_name, title, event_at, seen_pass, normalizer_version) "
                "VALUES (:u, 'loved', '', 'artist', 'song', 'Artist', 'Song', :at, 0, 1)"
            ),
            {"u": user, "at": _LOVED_AT},
        )
    engine = create_app_engine(test_db_env)
    try:
        result = await LovedLikeWriter(engine).apply_like(user, "artist", "song")
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    assert result is LikeWriteResult.IMPORTED
    assert await _scalars(world, "SELECT track_id FROM track_like WHERE user_id = :u", u=user) == [expected]


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_3_playlist_por_ruta_de_anadir_y_pista_inicial(
    test_db_env: Settings, world, fused: bool
) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    engine = create_app_engine(test_db_env)
    try:
        async with engine.begin() as connection:
            empty = (await create_playlist(connection, user, "vacia", None, None)).playlist.id
            with_initial = (await create_playlist(connection, user, "inicial", None, absorbed)).playlist.id
            await add_item(connection, user, empty, absorbed, allow_duplicate=False)
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    for playlist in (empty, with_initial):
        assert await _scalars(
            world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist
        ) == [expected]


async def _resolve_to(world, resolution_id: uuid.UUID, track_id: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'resolved_auto', track_id = :t WHERE id = :r"),
            {"t": track_id, "r": resolution_id},
        )


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_4_importacion_con_un_mapeo_a_una_fusionada(
    test_db_env: Settings, world, fused: bool
) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    source = _source()
    engine = create_app_engine(test_db_env)
    try:
        _, first = await _import(engine, user, [source], download=False)
        await _resolve_to(world, await _resolution_of(world, first), absorbed)
        # Con el mapeo ya resuelto la importacion termina sola: no pasa por `resolving` (como `_import`).
        playlist_id = _spotify_id()
        result = _result(playlist_id, (_imported_track(0, source),))
        imports = PlaylistImportService(engine, _Provider(result))
        record = await imports.start(
            user, _url(playlist_id), download=False, allow_duplicate=False, can_download=False
        )
        assert await imports.run_reading(record.id) == "finished"
        second = (await imports.get(user, record.id)).playlist_id
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    assert await _scalars(
        world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=second
    ) == [expected]


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_5_rellenar_filas_pendientes(test_db_env: Settings, world, fused: bool) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    engine = create_app_engine(test_db_env)
    try:
        _, playlist = await _import(engine, user, [_source()], download=False)
        resolution_id = await _resolution_of(world, playlist)
        async with engine.begin() as connection:
            filled = await matching_store.adopt_resolved_mapping(
                connection, resolution_id=resolution_id, mapped_resolution_id=resolution_id, track_id=absorbed
            )
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    assert filled == 1
    assert await _scalars(
        world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist
    ) == [expected]


@pytest.mark.parametrize("fused", [True, False])
async def test_escritor_6_cola_de_loves(test_db_env: Settings, world, fused: bool) -> None:
    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=fused)
    await _link(world, user)
    engine = create_app_engine(test_db_env)
    try:
        async with engine.begin() as connection:
            queued = await enqueue_love(connection, user, absorbed)
    finally:
        await engine.dispose()

    expected = survivor if fused else absorbed
    assert queued is True
    assert await _scalars(world, "SELECT track_id FROM lastfm_love_queue WHERE user_id = :u", u=user) == [
        expected
    ]


# --- 1. La carrera, con el `FOR UPDATE` real del merge ---------------------------------------------------------


async def _wait_until_someone_waits_on_a_lock(engine, *, timeout: float = 10.0) -> None:
    # `pg_locks` y no `pg_stat_activity`: esta ultima oculta el detalle de sesiones de otro rol.
    sql = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        async with engine.connect() as connection:
            if (await connection.execute(sql)).scalar_one() > 0:
                return
        await asyncio.sleep(0.05)
    raise AssertionError("ninguna transaccion llego a esperar un bloqueo: el solape no se produjo")


async def _act_while_merge_is_open(test_db_env: Settings, actor, absorbed, survivor, act) -> None:
    """El merge tiene A y B bloqueadas y **sin confirmar**; `act(connection)` empieza ahora, con el id de A.

    Orden fijado por la base y no por `sleep`: se espera a que haya una sesion **bloqueada** antes de confirmar
    el merge. Con un `SELECT` normal la accion obtiene A al instante y escribe sobre A (el `INSERT` se bloquea
    despues en la FK, que tambien espera al merge; el `DELETE` ni siquiera se bloquea y se pierde).
    """
    app = create_app_engine(test_db_env)
    watcher = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    merge_connection = await app.connect()
    merge_transaction = await merge_connection.begin()
    like_task: asyncio.Task | None = None
    try:
        await _write_audit(merge_connection, actor, absorbed, (merge_id := uuid.uuid4()))
        await merge_connection.execute(
            _CALL_SQL,
            {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
        )

        async def run() -> None:
            async with app.begin() as connection:
                await act(connection)

        like_task = asyncio.create_task(run())
        await _wait_until_someone_waits_on_a_lock(watcher)
        assert not like_task.done(), "la escritura termino sin esperar al merge: no hay bloqueo entre los dos"

        await merge_transaction.commit()
        await asyncio.wait_for(like_task, timeout=10)
    finally:
        if merge_transaction.is_active:
            await merge_transaction.rollback()
        await merge_connection.close()
        if like_task is not None:
            # Con el merge ya cerrado la escritura no puede quedarse esperando: se espera, no se cancela.
            await asyncio.gather(like_task, return_exceptions=True)
        await watcher.dispose()
        await app.dispose()


async def _drop_user(test_db_env: Settings, user: uuid.UUID) -> None:
    await _owner(test_db_env, "DELETE FROM track_like WHERE user_id = :u", {"u": user})
    await _owner(test_db_env, "DELETE FROM app_user WHERE id = :u", {"u": user})


async def test_like_concurrente_con_un_merge_cae_en_la_superviviente(test_db_env: Settings, actor) -> None:
    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = [await _track(test_db_env) for _ in range(2)]
    try:

        async def give_like(connection) -> None:
            await put_like(connection, user, absorbed)

        await _act_while_merge_is_open(test_db_env, actor, absorbed, survivor, give_like)

        rows = await _owner_rows(
            test_db_env, "SELECT track_id FROM track_like WHERE user_id = :u", {"u": user}
        )
        assert [row[0] for row in rows] == [survivor], (
            f"el like debia caer en la superviviente {survivor} y cayo en {[row[0] for row in rows]} "
            f"(absorbida: {absorbed})"
        )
    finally:
        await _drop_user(test_db_env, user)


async def test_borrado_concurrente_con_un_merge_quita_el_like_de_la_superviviente(
    test_db_env: Settings, actor
) -> None:
    """El like esta en B; el cliente instalado borra con el id de A mientras el merge esta abierto."""
    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = [await _track(test_db_env) for _ in range(2)]
    try:
        await _owner(
            test_db_env,
            "INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)",
            {"u": user, "t": survivor},
        )

        async def remove_like(connection) -> None:
            await delete_like(connection, user, absorbed)

        await _act_while_merge_is_open(test_db_env, actor, absorbed, survivor, remove_like)

        rows = await _owner_rows(
            test_db_env, "SELECT track_id FROM track_like WHERE user_id = :u", {"u": user}
        )
        assert rows == [], f"el like de la superviviente debia quedar borrado y quedan {[r[0] for r in rows]}"
    finally:
        await _drop_user(test_db_env, user)


# --- 2b. El expediente y la fila de playlist dicen lo mismo ------------------------------------------------------


@pytest.mark.parametrize("path", ["chosen_trackless", "queued"])
async def test_el_expediente_y_el_item_apuntan_a_la_misma_pista(
    test_db_env: Settings, world, path: str
) -> None:
    from melora.matching.models import Resolution, ResolutionState
    from tests.integration.test_playlist_import_runner_smoke import _candidate

    user = await _user(test_db_env, world)
    absorbed, survivor = await _two_tracks(world, fused=True)
    engine = create_app_engine(test_db_env)
    try:
        _, playlist = await _import(engine, user, [_source()], download=False)
        resolution_id = await _resolution_of(world, playlist)
        async with engine.begin() as connection:
            if path == "chosen_trackless":
                async with world.engine.begin() as owner:
                    await owner.execute(
                        text("UPDATE match_resolution SET state = 'needs_choice' WHERE id = :r"),
                        {"r": resolution_id},
                    )
                filled = await matching_store.settle_chosen_trackless(
                    connection, resolution_id, video_id="abcdefghijk", track_id=absorbed
                )
            else:
                filled = await matching_store.settle_queued(
                    connection,
                    resolution_id,
                    Resolution(state=ResolutionState.RESOLVED_AUTO, chosen=_candidate("abcdefghijk")),
                    track_id=absorbed,
                )
    finally:
        await engine.dispose()

    assert filled == 1
    in_resolution = await _scalars(world, "SELECT track_id FROM match_resolution WHERE id = :r", r=resolution_id)
    in_item = await _scalars(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist)
    assert in_item == [survivor]
    assert in_resolution == in_item, "el expediente y el item de playlist deben apuntar a la misma pista viva"


# --- 3. Admision de descarga (`ensure_playable`, spec §4.6) ----------------------------------------------------


async def test_admision_concurrente_con_un_merge_deja_el_job_en_la_superviviente(
    test_db_env: Settings, actor
) -> None:
    """Merge abierto; se admite una descarga con el id de A. El job tiene que colgar de B, no de A.

    `ensure_playable` abre su propia transaccion y conexion, asi que la accion ignora la conexion que le pasa
    `_act_while_merge_is_open` (que solo mantiene el merge abierto).
    """
    from melora.acquisition.models import RequesterOrigin
    from melora.acquisition.service import AcquisitionService
    from melora.acquisition.settings import AcquisitionSettings

    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = [await _track(test_db_env) for _ in range(2)]
    variant_of_absorbed = (
        await _owner_rows(test_db_env, "SELECT variant_key FROM track WHERE id = :t", {"t": absorbed})
    )[0][0]
    await _owner(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) VALUES (:id, :t, :v, 'asserted')",
        {"id": uuid.uuid4(), "t": survivor, "v": f"s5-{survivor.hex[:12]}"},
    )
    service_engine = create_app_engine(test_db_env)
    try:

        async def admit(_connection) -> None:
            await AcquisitionService(
                engine=service_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
            ).ensure_playable(
                track_id=absorbed,
                variant_key=variant_of_absorbed,
                user_id=user,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            )

        await _act_while_merge_is_open(test_db_env, actor, absorbed, survivor, admit)

        jobs = await _owner_rows(
            test_db_env,
            "SELECT track_id FROM acquisition_job WHERE track_id IN (:a, :b)",
            {"a": absorbed, "b": survivor},
        )
        assert [row[0] for row in jobs] == [survivor], (
            f"el job debia colgar de la superviviente {survivor} y cuelga de {[row[0] for row in jobs]} "
            f"(absorbida: {absorbed})"
        )
    finally:
        both = {"a": absorbed, "b": survivor}
        for sql in (
            "DELETE FROM job_event WHERE job_id IN (SELECT id FROM acquisition_job WHERE track_id IN (:a, :b))",
            "DELETE FROM job_attempt WHERE job_id IN (SELECT id FROM acquisition_job WHERE track_id IN (:a, :b))",
            "DELETE FROM job_requester WHERE job_id IN (SELECT id FROM acquisition_job WHERE track_id IN (:a, :b))",
            "DELETE FROM acquisition_job WHERE track_id IN (:a, :b)",
            "DELETE FROM track_recording WHERE track_id IN (:a, :b)",
        ):
            await _owner(test_db_env, sql, both)
        await _drop_user(test_db_env, user)
        await service_engine.dispose()


# --- 3. Un merge atascado no deja esperar para siempre -----------------------------------------------------------


async def test_un_merge_atascado_hace_fallar_la_escritura_en_el_tiempo_fijado(
    test_db_env: Settings, actor
) -> None:
    """El merge nunca confirma: la escritura de oyente vence por `lock_timeout` (55P03) en vez de esperar."""
    from melora.data.advisory_lock import is_lock_timeout
    from melora.platform.errors import DatabaseUnavailableError
    from melora.platform.live_track import TracksBusyError

    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = [await _track(test_db_env) for _ in range(2)]
    app = create_app_engine(test_db_env)
    merge_connection = await app.connect()
    merge_transaction = await merge_connection.begin()
    try:
        await _write_audit(merge_connection, actor, absorbed, (merge_id := uuid.uuid4()))
        await merge_connection.execute(
            _CALL_SQL,
            {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
        )

        async def like() -> None:
            async with app.begin() as connection:
                await put_like(connection, user, absorbed)

        started = asyncio.get_running_loop().time()
        with pytest.raises(TracksBusyError) as raised:
            # Con el tope quitado la escritura espera al merge y `wait_for` vence antes que ella.
            await asyncio.wait_for(like(), timeout=8)
        elapsed = asyncio.get_running_loop().time() - started
        # Subtipo de `DatabaseUnavailableError` (las rutas y el runner de loved ya lo tratan), con el 55P03 de causa.
        assert isinstance(raised.value, DatabaseUnavailableError)
        assert is_lock_timeout(raised.value.__cause__)
        assert 1.5 <= elapsed < 6, f"debia vencer a los ~2 s y tardo {elapsed:.1f} s"
    finally:
        await merge_transaction.rollback()
        await merge_connection.close()
        await app.dispose()
        await _drop_user(test_db_env, user)


async def test_el_tope_de_espera_no_contagia_al_resto_de_la_transaccion(test_db_env: Settings) -> None:
    """El `lock_timeout` de 2 s solo acota el bloqueo de pistas: despues vuelve al valor previo del llamante.

    Si no, el `FOR UPDATE` de `acquisition/store.find_live_job`, que espera a proposito (H3), fallaria a los 2 s.
    """
    from melora.platform.live_track import lock_live_track_ids

    track = await _track(test_db_env)
    app = create_app_engine(test_db_env)
    try:
        async with app.begin() as connection:
            await connection.execute(text("SELECT set_config('lock_timeout', '7s', true)"))
            await lock_live_track_ids(connection, [track])
            after = (await connection.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
        assert after == "7s"
    finally:
        await app.dispose()
