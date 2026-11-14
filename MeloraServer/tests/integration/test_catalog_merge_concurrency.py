"""M24d I3: concurrencia del merge (spec m24d §5.1, fila I3) contra `melora_ci`.

Cada solape es determinista: se espera a que `pg_locks` muestre un bloqueo sin conceder (nunca un `sleep` fijo
como sincronizacion) y toda espera lleva tope de tiempo, porque una prueba de concurrencia colgada bloquea la
base para todas las demas.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.publication import publish_audio
from melora.acquisition.worker import _publication_is_cancelled
from melora.data.engine import create_app_engine, create_worker_engine
from melora.platform.config import Settings
from tests.integration.test_catalog_merge_tracks_cancel import _job, cancel  # noqa: F401  (fixture `cancel`)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (fixture `actor`)
    _CALL_SQL,
    _INSERT_AUDIT_SQL,
    _owner,
    _owner_rows,
    _sqlstate,
    _track,
    _write_audit,
    actor,
)
from tests.integration.test_merged_track_writers_lock import _wait_until_someone_waits_on_a_lock
from tests.integration.test_user_deletion import _insert_user

_TIMEOUT = 10.0
_SOURCE_REF = "m24d-i3"


def _merge_params(merge_id: uuid.UUID, absorbed: uuid.UUID, survivor: uuid.UUID) -> dict:
    return {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None}


async def _merged_into_of(settings: Settings, track_id: uuid.UUID):
    return (await _owner_rows(settings, "SELECT merged_into_id FROM track WHERE id = :t", {"t": track_id}))[0][0]


# --- 2. Merges cruzados A->B y B->A --------------------------------------------------------------------------------


async def test_merges_cruzados_uno_da_stale_y_nunca_se_forma_un_ciclo(test_db_env: Settings, actor) -> None:
    """T1 fusiona A en B y sigue abierta; T2 fusiona B en A. T2 espera al bloqueo de T1 (mismo orden de id, asi que
    no hay interbloqueo) y, al confirmar T1, relee A ya fusionada: `P0M10` (stale).

    Demuestra: orden global de bloqueos + relectura bajo el bloqueo. No demuestra el camino `busy` (ver la prueba
    siguiente) ni ids en orden inverso: el orden de bloqueo es por `id`, no por argumento, y el `ORDER BY` es el
    mismo para los dos sentidos por construccion.
    """
    a, b = await _track(test_db_env), await _track(test_db_env)
    app = create_app_engine(test_db_env)
    watcher = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    first = await app.connect()
    first_tx = await first.begin()
    second_task: asyncio.Task | None = None
    try:
        first_id = uuid.uuid4()
        await _write_audit(first, actor, a, first_id)
        await first.execute(_CALL_SQL, _merge_params(first_id, a, b))

        async def second_merge() -> None:
            async with app.begin() as connection:
                second_id = uuid.uuid4()
                await _write_audit(connection, actor, b, second_id)
                await connection.execute(_CALL_SQL, _merge_params(second_id, b, a))

        second_task = asyncio.create_task(second_merge())
        await _wait_until_someone_waits_on_a_lock(watcher)
        assert not second_task.done(), "la fusion cruzada termino sin esperar a la primera"

        await first_tx.commit()
        with pytest.raises(DBAPIError) as caught:
            await asyncio.wait_for(second_task, timeout=_TIMEOUT)
        assert _sqlstate(caught.value) == "P0M10", str(caught.value)
    finally:
        if first_tx.is_active:
            await first_tx.rollback()
        await first.close()
        if second_task is not None:
            await asyncio.gather(second_task, return_exceptions=True)
        await watcher.dispose()
        await app.dispose()

    assert await _merged_into_of(test_db_env, a) == b
    assert await _merged_into_of(test_db_env, b) is None
    merges = await _owner_rows(test_db_env, "SELECT absorbed_id, survivor_id FROM catalog_merge")
    assert [tuple(row) for row in merges] == [(a, b)], "exactamente una de las dos fusiones debe quedar hecha"


async def test_merges_cruzados_con_lock_timeout_da_busy_y_no_deja_ciclo(test_db_env: Settings, actor) -> None:
    """Igual que la anterior, pero la segunda transaccion lleva `lock_timeout` (como la ruta real): `55P03`.

    Demuestra que la espera acotada falla limpia (el llamador la traduce a `busy`) y que la primera sigue
    pudiendo confirmar despues. No demuestra la traduccion HTTP a `busy`: eso es de la ruta (S7a).
    """
    a, b = await _track(test_db_env), await _track(test_db_env)
    app = create_app_engine(test_db_env)
    first = await app.connect()
    first_tx = await first.begin()
    try:
        first_id = uuid.uuid4()
        await _write_audit(first, actor, a, first_id)
        await first.execute(_CALL_SQL, _merge_params(first_id, a, b))

        async def second_merge() -> None:
            async with app.begin() as connection:
                await connection.execute(text("SET LOCAL lock_timeout = '300ms'"))
                second_id = uuid.uuid4()
                await _write_audit(connection, actor, b, second_id)
                await connection.execute(_CALL_SQL, _merge_params(second_id, b, a))

        with pytest.raises(DBAPIError) as caught:
            await asyncio.wait_for(second_merge(), timeout=_TIMEOUT)
        assert _sqlstate(caught.value) == "55P03", str(caught.value)
        await first_tx.commit()
    finally:
        if first_tx.is_active:
            await first_tx.rollback()
        await first.close()
        await app.dispose()

    assert await _merged_into_of(test_db_env, a) == b
    assert await _merged_into_of(test_db_env, b) is None


# --- 3. Segunda barrera del criterio de `xmin` (H2): `pg_xact_status(...) = 'in progress'` ---------------------------


async def test_una_auditoria_ajena_confirmada_tras_el_for_update_no_vale(test_db_env: Settings, actor) -> None:
    """En `READ COMMITTED` una fila de auditoria de **otra** transaccion que confirma despues de nuestro
    `FOR UPDATE` se hace visible, y si su xid es posterior al nuestro tiene `delta > 0`: la primera barrera
    (`d.delta >= 0`) la deja pasar y solo la rechaza la segunda (`= 'in progress'`; la fila esta `committed`).

    Montaje: la transaccion del merge fuerza su xid primero; la escritora (rol propietario) toma un xid posterior,
    bloquea las pistas y escribe la auditoria con el `merge_id` del merge; el merge se bloquea en el `FOR UPDATE`;
    la escritora confirma. Esperado: `P0M20`.

    Demuestra solo esa barrera. No demuestra la primera (`delta >= 0`): esa la cubren las pruebas de I1a.
    """
    a, b = await _track(test_db_env), await _track(test_db_env)
    app = create_app_engine(test_db_env)
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    watcher = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    merge_conn = await app.connect()
    merge_tx = await merge_conn.begin()
    writer = await owner.connect()
    writer_tx = await writer.begin()
    merge_task: asyncio.Task | None = None
    try:
        merge_xid = (await merge_conn.execute(text("SELECT pg_current_xact_id()::text::bigint"))).scalar_one()
        writer_xid = (await writer.execute(text("SELECT pg_current_xact_id()::text::bigint"))).scalar_one()
        assert writer_xid > merge_xid, "premisa rota: el xid de la escritora debia ser posterior al del merge"

        merge_id = uuid.uuid4()
        await writer.execute(
            text("SELECT id FROM track WHERE id IN (:a, :b) ORDER BY id FOR UPDATE"), {"a": a, "b": b}
        )
        user_id, session_id = actor
        await writer.execute(
            _INSERT_AUDIT_SQL,
            {
                "id": uuid.uuid4(),
                "action": "catalog.track.merged",
                "resource_id": str(a),
                "user_id": user_id,
                "session_id": session_id,
                "summary": json.dumps({"merge_id": str(merge_id)}),
            },
        )

        merge_task = asyncio.create_task(merge_conn.execute(_CALL_SQL, _merge_params(merge_id, a, b)))
        await _wait_until_someone_waits_on_a_lock(watcher)
        assert not merge_task.done(), "el merge no espero al bloqueo de la escritora"

        await writer_tx.commit()
        with pytest.raises(DBAPIError) as caught:
            await asyncio.wait_for(merge_task, timeout=_TIMEOUT)
        assert _sqlstate(caught.value) == "P0M20", str(caught.value)
    finally:
        if writer_tx.is_active:
            await writer_tx.rollback()
        await writer.close()
        if merge_task is not None:
            await asyncio.gather(merge_task, return_exceptions=True)
        if merge_tx.is_active:
            await merge_tx.rollback()
        await merge_conn.close()
        await watcher.dispose()
        await owner.dispose()
        await app.dispose()

    assert await _merged_into_of(test_db_env, a) is None
    committed = await _owner_rows(
        test_db_env, "SELECT count(*) FROM audit_event WHERE action = 'catalog.track.merged'"
    )
    assert committed[0][0] == 1, "premisa rota: la auditoria ajena debia estar confirmada"


# --- 4. La carrera de la publicacion del worker (§4.5, hueco conocido de S7c) -----------------------------------------

_GOOD_METADATA = json.dumps(
    {
        "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
        "format": {"format_name": "matroska,webm", "duration": "149.181000", "bit_rate": "125097"},
    }
).encode()


async def _fake_ffprobe(argv):
    if "-select_streams" in argv:
        flag = argv[argv.index("-select_streams") + 1]
        if flag == "v":
            return (0, b"", b"")
        if flag == "a":
            return (0, b"0\n", b"")
    return (0, _GOOD_METADATA, b"")


@pytest.fixture
async def published_audio_cleanup(test_db_env: Settings):
    yield
    await _owner(test_db_env, "DELETE FROM track_asset WHERE asset_id IN (SELECT id FROM audio_asset WHERE source_ref = :s)", {"s": _SOURCE_REF})
    await _owner(test_db_env, "DELETE FROM audio_asset WHERE source_ref = :s", {"s": _SOURCE_REF})


async def test_publicacion_concurrente_con_un_merge_interbloquea_y_no_deja_audio_colgado_de_la_absorbida(
    test_db_env: Settings, actor, cancel, published_audio_cleanup, tmp_path: Path
) -> None:
    """La carrera de §4.5 («queda un hueco real de carrera»), montada con las piezas reales del worker.

    Secuencia: el worker bloquea el job `FOR KEY SHARE` (`_publication_is_cancelled`); el merge bloquea las
    pistas, lee el audio (A no tiene) y se queda esperando el job; el worker publica sobre A (`publish_audio`).

    Medido: **la carrera NO deja el audio colgado de A.** El `INSERT` en `track_asset` hace que la FK tome
    `FOR KEY SHARE` sobre la fila de A, que el merge tiene `FOR UPDATE`: el worker espera al merge y el merge al
    worker, y PostgreSQL detecta el interbloqueo (`40P01`, tras `deadlock_timeout`). Lo que sigue es un aborto,
    no un estado corrupto: la victima es la transaccion que lleva mas tiempo esperando, el merge, que
    `track_merge._translate` ya traduce. Si la victima fuese el worker, el job fallaria y se reintentaria.

    Se exige solo lo que importa: se produce exactamente un `40P01` y **nunca** queda un `track_asset` colgado de
    una pista fusionada. No se fija quien es la victima (depende del temporizador de PostgreSQL); la observada es
    el merge, con la publicacion confirmada sobre A y A sin fusionar.

    No demuestra: que un merge reintentado despues de esto acabe moviendo el audio (lo cubre
    `test_catalog_merge_tracks_audio`), ni el coste de UX de un merge abortado por la carrera.
    """
    a, b = await _track(test_db_env), await _track(test_db_env)
    job_id = await _job(test_db_env, a, "downloading")
    downloaded = tmp_path / "pista.webm"
    downloaded.write_bytes(uuid.uuid4().bytes)

    app = create_app_engine(test_db_env)
    worker = create_worker_engine(test_db_env)
    watcher = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker_conn = await worker.connect()
    worker_tx = await worker_conn.begin()
    merge_conn = await app.connect()
    merge_tx = await merge_conn.begin()
    merge_task = publish_task = None
    try:
        assert await _publication_is_cancelled(worker_conn, job_id=job_id) is False
        merge_id = uuid.uuid4()
        await _write_audit(merge_conn, actor, a, merge_id)
        merge_task = asyncio.create_task(merge_conn.execute(_CALL_SQL, _merge_params(merge_id, a, b)))
        await _wait_until_someone_waits_on_a_lock(watcher)
        assert not merge_task.done(), "el merge no espero al job: el solape no se produjo"

        publish_task = asyncio.create_task(
            publish_audio(
                worker_conn,
                track_id=a,
                downloaded_file=downloaded,
                expected_duration_ms=149181,
                source_kind="test",
                source_ref=_SOURCE_REF,
                acquired_by_source_id=None,
                media_root=tmp_path / "media",
                run_ffprobe=_fake_ffprobe,
            )
        )
        done, pending = await asyncio.wait([merge_task, publish_task], timeout=_TIMEOUT)
        assert not pending, "ni el merge ni la publicacion terminaron: ni siquiera el interbloqueo se resolvio"
        outcomes = {"merge": merge_task.exception(), "publish": publish_task.exception()}
        failed = {name: error for name, error in outcomes.items() if error is not None}
        assert len(failed) == 1, f"debia abortarse exactamente una de las dos y fue: {outcomes}"
        (loser, error), = failed.items()
        assert isinstance(error, DBAPIError) and _sqlstate(error) == "40P01", repr(error)

        # Quien no perdio confirma; quien perdio deshace.
        for tx, name in ((merge_tx, "merge"), (worker_tx, "publish")):
            if name == loser:
                await tx.rollback()
            else:
                await tx.commit()
    finally:
        await asyncio.gather(*[t for t in (merge_task, publish_task) if t], return_exceptions=True)
        for tx in (worker_tx, merge_tx):
            if tx.is_active:
                await tx.rollback()
        await worker_conn.close()
        await merge_conn.close()
        await watcher.dispose()
        await worker.dispose()
        await app.dispose()

    hanging = await _owner_rows(
        test_db_env,
        "SELECT ta.track_id FROM track_asset AS ta JOIN track AS t ON t.id = ta.track_id "
        "WHERE t.merged_into_id IS NOT NULL AND t.id IN (:a, :b)",
        {"a": a, "b": b},
    )
    assert hanging == [], f"audio colgado de una pista fusionada: {hanging}"


# --- 1. El resto de escritores, contra el `FOR UPDATE` real del merge (S5 solapo like, borrado y admision) --------------


async def _clean_writers(settings: Settings, user: uuid.UUID) -> None:
    for sql in (
        "DELETE FROM playlist_item WHERE playlist_id IN (SELECT id FROM playlist WHERE user_id = :u)",
        "DELETE FROM playlist WHERE user_id = :u",
        "DELETE FROM lastfm_love_queue WHERE user_id = :u",
        "DELETE FROM lastfm_link WHERE user_id = :u",
        "DELETE FROM app_user WHERE id = :u",
    ):
        await _owner(settings, sql, {"u": user})


async def test_anadir_a_playlist_concurrente_con_un_merge_cae_en_la_superviviente(
    test_db_env: Settings, actor
) -> None:
    """Demuestra el solape determinista de `add_item` con el merge abierto. No demuestra la importacion de
    playlist (`PlaylistImportService` abre sus propias transacciones por fases y no se puede enganchar a la
    conexion del solape): esa solo esta cubierta en secuencial por `test_escritor_4_*` de S5, que prueba el
    resultado con A ya fusionada pero no la espera.
    """
    from melora.library.playlist_store import add_item, create_playlist
    from tests.integration.test_merged_track_writers_lock import _act_while_merge_is_open

    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = await _track(test_db_env), await _track(test_db_env)
    app = create_app_engine(test_db_env)
    try:
        async with app.begin() as connection:
            playlist = (await create_playlist(connection, user, "i3", None, None)).playlist.id

        async def add(connection) -> None:
            await add_item(connection, user, playlist, absorbed, allow_duplicate=False)

        await _act_while_merge_is_open(test_db_env, actor, absorbed, survivor, add)
        rows = await _owner_rows(test_db_env, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", {"p": playlist})
        assert [row[0] for row in rows] == [survivor]
    finally:
        await app.dispose()
        await _clean_writers(test_db_env, user)


async def test_encolar_un_love_concurrente_con_un_merge_cae_en_la_superviviente(
    test_db_env: Settings, actor
) -> None:
    from melora.lastfm.love_enqueue import enqueue_love
    from tests.integration.test_merged_track_writers_lock import _act_while_merge_is_open

    user, _ = await _insert_user(test_db_env)
    absorbed, survivor = await _track(test_db_env), await _track(test_db_env)
    try:
        await _owner(
            test_db_env,
            "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext, "
            "session_key_key_version, status) VALUES (:u, :n, :k, :c, 1, 'linked')",
            {"u": user, "n": f"I3{user.hex[:8]}", "k": f"i3{user.hex[:8]}", "c": b"\x01sk"},
        )

        async def love(connection) -> None:
            assert await enqueue_love(connection, user, absorbed) is True

        await _act_while_merge_is_open(test_db_env, actor, absorbed, survivor, love)
        rows = await _owner_rows(test_db_env, "SELECT track_id FROM lastfm_love_queue WHERE user_id = :u", {"u": user})
        assert [row[0] for row in rows] == [survivor]
    finally:
        await _clean_writers(test_db_env, user)
