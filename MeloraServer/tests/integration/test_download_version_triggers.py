"""Disparadores de `acquisition_job` sobre el contador de version.

`test_migrations.py::test_0034_...` cubre catalogo, permisos y downgrade, y un caso
basico. Aqui se prueba el comportamiento con avisos `LISTEN` y varios solicitantes:

- un `UPDATE` de estado confirmado como `melora_worker` (sin privilegios sobre
  `job_requester` ni el contador) sube al solicitante `active` y avisa;
- un job compartido sube a todos los `active` en 1 y no toca a un `cancelled`;
- el latido del lease y las columnas de progreso no suben ni avisan.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION
from tests.integration.test_download_version_counter import (
    _DELIVERY_TIMEOUT_SECONDS,
    _SILENCE_SECONDS,
    _drain_for,
    _listen,
    _owner_execute,
    _owner_scalar,
    _Seeded,
    _seed_job,
    _unseed,
)
from tests.integration.test_migrations import _as_worker, _download_version


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings) -> None:
    await apply_migrations()


async def _add_requester(settings: Settings, seeded: _Seeded, user_id, state: str) -> None:
    await _owner_execute(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (:i, :j, :u, 'explicit_download', :s)",
        {"i": uuid.uuid4(), "j": seeded.job_id, "u": user_id, "s": state},
    )


async def _add_user(settings: Settings, tag: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    name = f"dvt-{tag}-{user_id.hex[:8]}"
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
        "created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), "
        f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, {TEST_DIGEST_VERSION})",
        {"id": user_id, "n": name},
    )
    return user_id


async def _drop_users(settings: Settings, user_ids: list[uuid.UUID]) -> None:
    for user_id in user_ids:
        await _owner_execute(settings, "DELETE FROM app_user WHERE id = :u", {"u": user_id})


_STATE_CHANGE = "UPDATE acquisition_job SET state = 'downloading', phase = 'fetching' WHERE id = :j"


async def test_update_de_estado_del_worker_sube_al_solicitante_active_y_avisa(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    await _add_requester(test_db_env, seeded, seeded.user_id, "active")
    listener, received = await _listen(test_db_env)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        await _drain_for(received, _SILENCE_SECONDS)

        await _as_worker(test_db_env, _STATE_CHANGE, {"j": seeded.job_id})

        assert await _download_version(test_db_env, seeded.user_id) == before + 1
        payload = await asyncio.wait_for(received.get(), _DELIVERY_TIMEOUT_SECONDS)
        assert payload == ""
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)


async def test_job_compartido_sube_a_los_active_y_no_mueve_al_cancelled(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    user_two = await _add_user(test_db_env, "u2")
    user_three = await _add_user(test_db_env, "u3")
    listener, received = await _listen(test_db_env)
    try:
        await _add_requester(test_db_env, seeded, seeded.user_id, "active")
        await _add_requester(test_db_env, seeded, user_two, "active")
        await _add_requester(test_db_env, seeded, user_three, "cancelled")
        users = (seeded.user_id, user_two, user_three)
        before = [await _download_version(test_db_env, user) for user in users]
        await _drain_for(received, _SILENCE_SECONDS)

        await _as_worker(test_db_env, _STATE_CHANGE, {"j": seeded.job_id})

        after = [await _download_version(test_db_env, user) for user in users]
        assert after == [before[0] + 1, before[1] + 1, before[2]]
        await asyncio.sleep(_SILENCE_SECONDS)
        notified = []
        while not received.empty():
            notified.append(received.get_nowait())
        assert notified == [""]
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)
        await _drop_users(test_db_env, [user_two, user_three])


@pytest.mark.parametrize(
    "assignment",
    [
        pytest.param("lease_expires_at = now() + interval '1 minute'", id="latido-del-lease"),
        pytest.param(
            "bytes_done = 10, bytes_total = 100, progress_updated_at = now()", id="progreso"
        ),
    ],
)
async def test_latido_y_progreso_no_suben_el_contador_ni_avisan(
    test_db_env: Settings, assignment: str
) -> None:
    seeded = await _seed_job(test_db_env)
    await _add_requester(test_db_env, seeded, seeded.user_id, "active")
    listener, received = await _listen(test_db_env)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        await _drain_for(received, _SILENCE_SECONDS)

        # La lease la escribe `melora_renew_lease` (definer del propietario), no el
        # worker (0038): el latido se ejerce con el rol propietario.
        write = _owner_execute if "lease_expires_at" in assignment else _as_worker
        await write(
            test_db_env,
            f"UPDATE acquisition_job SET {assignment} WHERE id = :j",
            {"j": seeded.job_id},
        )

        assert await _download_version(test_db_env, seeded.user_id) == before
        assert await _drain_for(received, _SILENCE_SECONDS) == []
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)


async def test_commit_del_worker_y_borrado_a_medias_del_usuario_no_se_interbloquean(
    test_db_env: Settings,
) -> None:
    """Orden inverso: el borrado de un usuario frente al escritor.

    El borrado de U esta a mitad (cascada hecha, fila del contador bloqueada, sin
    confirmar). El worker cambia el estado de un job de U y confirma: su disparador
    toma la clave 10 y hace `UPDATE` de la fila del contador, que espera al borrado.
    Como el borrado no toma la clave 10, termina y libera la fila; el `UPDATE` del
    worker no encuentra fila y ambos confirman. Si el borrado tomara la clave 10 al
    empezar, el worker (que ya la tendria) y el borrado se esperarian.
    """
    seeded = await _seed_job(test_db_env)
    await _add_requester(test_db_env, seeded, seeded.user_id, "active")
    deleter_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)

    async def commit_worker_change() -> None:
        async with worker_engine.connect() as worker:
            transaction = await worker.begin()
            await worker.execute(text(_STATE_CHANGE), {"j": seeded.job_id})
            # El disparador diferido corre aqui, al confirmar.
            await transaction.commit()

    loop = asyncio.get_running_loop()
    started_at = loop.time()
    try:
        async with deleter_engine.connect() as deleter:
            deletion = await deleter.begin()
            await deleter.execute(
                text("DELETE FROM app_user WHERE id = :u"), {"u": seeded.user_id}
            )

            worker_task = asyncio.create_task(commit_worker_change())
            await asyncio.sleep(_SILENCE_SECONDS)
            # El worker espera la fila del contador que el borrado tiene bloqueada.
            assert not worker_task.done()

            await deletion.commit()

        await asyncio.wait_for(worker_task, _DELIVERY_TIMEOUT_SECONDS)
        assert loop.time() - started_at < 10
        remaining = await _owner_scalar(
            test_db_env, "SELECT count(*) FROM app_user WHERE id = :u", {"u": seeded.user_id}
        )
        assert remaining == 0
    finally:
        await deleter_engine.dispose()
        await worker_engine.dispose()
        await _unseed(test_db_env, seeded)


async def _add_second_job(settings: Settings, seeded: _Seeded) -> uuid.UUID:
    """Otro job de la misma pista y del mismo solicitante `active`, para que dos
    transacciones no compitan por la fila de `acquisition_job`."""
    job_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, "
        "first_eligible_at) VALUES (:j, :t, 'v2', 'queued', now(), now())",
        {"j": job_id, "t": seeded.track_id},
    )
    await _owner_execute(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (:i, :j, :u, 'explicit_download', 'active')",
        {"i": uuid.uuid4(), "j": job_id, "u": seeded.user_id},
    )
    return job_id


async def _drop_second_job(settings: Settings, job_id: uuid.UUID) -> None:
    await _owner_execute(settings, "DELETE FROM job_requester WHERE job_id = :j", {"j": job_id})
    await _owner_execute(settings, "DELETE FROM acquisition_job WHERE id = :j", {"j": job_id})


async def test_dos_transacciones_que_tocan_a_dos_usuarios_en_orden_inverso_no_se_interbloquean(
    test_db_env: Settings,
) -> None:
    """La clave 10 serializa los COMMIT: sin ella, T1 (X luego Y) y T2 (Y luego X)
    se esperarian en las filas del contador. Cada transaccion cambia jobs distintos
    (los segundos jobs de X e Y), para que solo compitan en los contadores."""
    x = await _seed_job(test_db_env)
    y = await _seed_job(test_db_env)
    await _add_requester(test_db_env, x, x.user_id, "active")
    await _add_requester(test_db_env, y, y.user_id, "active")
    x_second = await _add_second_job(test_db_env, x)
    y_second = await _add_second_job(test_db_env, y)
    first_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    second_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        before_x = await _download_version(test_db_env, x.user_id)
        before_y = await _download_version(test_db_env, y.user_id)
        async with first_engine.connect() as first, second_engine.connect() as second:
            first_tx = await first.begin()
            second_tx = await second.begin()
            await first.execute(text(_STATE_CHANGE), {"j": x.job_id})
            await first.execute(text(_STATE_CHANGE), {"j": y.job_id})
            await second.execute(text(_STATE_CHANGE), {"j": y_second})
            await second.execute(text(_STATE_CHANGE), {"j": x_second})
            outcomes = await asyncio.wait_for(
                asyncio.gather(first_tx.commit(), second_tx.commit(), return_exceptions=True),
                _DELIVERY_TIMEOUT_SECONDS + 5,
            )
        assert outcomes == [None, None]
        assert await _download_version(test_db_env, x.user_id) == before_x + 2
        assert await _download_version(test_db_env, y.user_id) == before_y + 2
    finally:
        await first_engine.dispose()
        await second_engine.dispose()
        await _drop_second_job(test_db_env, x_second)
        await _drop_second_job(test_db_env, y_second)
        await _unseed(test_db_env, x)
        await _unseed(test_db_env, y)


async def _collect_notifications(received: asyncio.Queue) -> list[str]:
    await asyncio.sleep(_SILENCE_SECONDS)
    payloads = []
    while not received.empty():
        payloads.append(received.get_nowait())
    return payloads


_BULK_ITEM_COUNT = 500


async def test_cancelar_un_lote_de_500_items_en_una_transaccion_sube_una_vez_y_avisa_una_vez(
    test_db_env: Settings,
) -> None:
    owner = await _add_user(test_db_env, "bulk")
    bulk_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, "
        "item_count) VALUES (:b, :u, 'playlist', 'p500', 'active', :n)",
        {"b": bulk_id, "u": owner, "n": _BULK_ITEM_COUNT},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_item (id, bulk_id, position, external_video_id, state) "
        "SELECT gen_random_uuid(), :b, g, 'vid' || g, 'active' "
        "FROM generate_series(1, :n) AS g",
        {"b": bulk_id, "n": _BULK_ITEM_COUNT},
    )
    listener, received = await _listen(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        before = await _download_version(test_db_env, owner)
        await _drain_for(received, _SILENCE_SECONDS)

        async with engine.begin() as connection:
            items = await connection.execute(
                text("UPDATE bulk_download_item SET state = 'cancelled' WHERE bulk_id = :b"),
                {"b": bulk_id},
            )
            assert items.rowcount == _BULK_ITEM_COUNT
            await connection.execute(
                text(
                    "UPDATE bulk_download_request SET state = 'cancelled', "
                    "cancelled_at = now() WHERE id = :b"
                ),
                {"b": bulk_id},
            )

        assert await _download_version(test_db_env, owner) == before + 1
        assert await _collect_notifications(received) == [""]
    finally:
        await engine.dispose()
        await listener.close()
        await _drop_users(test_db_env, [owner])


_INSERT_RESOLUTION = (
    "INSERT INTO match_resolution (id, target_title, target_artists, request_kind, "
    "requested_by_user_id, state) "
    "VALUES (:i, 'dvt', '[]'::jsonb, 'user_play', :u, 'needs_choice')"
)
_CHANGE_RESOLUTION = "UPDATE match_resolution SET target_title = 'dvt-cambiado' WHERE id = :i"


async def test_match_resolution_con_dueno_sube_y_avisa_y_sin_dueno_no_mueve_nada(
    test_db_env: Settings,
) -> None:
    owner = await _add_user(test_db_env, "res")
    resolution_owned, resolution_orphan = uuid.uuid4(), uuid.uuid4()
    listener, received = await _listen(test_db_env)
    try:
        await _owner_execute(test_db_env, _INSERT_RESOLUTION, {"i": resolution_owned, "u": owner})
        await _owner_execute(test_db_env, _INSERT_RESOLUTION, {"i": resolution_orphan, "u": None})
        await _drain_for(received, _SILENCE_SECONDS)

        before = await _download_version(test_db_env, owner)
        await _owner_execute(test_db_env, _CHANGE_RESOLUTION, {"i": resolution_owned})
        assert await _download_version(test_db_env, owner) == before + 1
        assert await asyncio.wait_for(received.get(), _DELIVERY_TIMEOUT_SECONDS) == ""
        await _drain_for(received, _SILENCE_SECONDS)

        # Sin dueno: confirma sin error y no se mueve ni el contador ni el canal.
        await _owner_execute(test_db_env, _CHANGE_RESOLUTION, {"i": resolution_orphan})
        await _owner_execute(
            test_db_env, "DELETE FROM match_resolution WHERE id = :i", {"i": resolution_orphan}
        )
        assert await _download_version(test_db_env, owner) == before + 1
        assert await _collect_notifications(received) == []
    finally:
        await listener.close()
        await _owner_execute(
            test_db_env,
            "DELETE FROM match_resolution WHERE id = ANY(:ids)",
            {"ids": [resolution_owned, resolution_orphan]},
        )
        await _drop_users(test_db_env, [owner])


async def _versions_after_job_change(
    settings: Settings, seeded: _Seeded, requester_state: str, statement: str
) -> tuple[int, int]:
    """(antes, despues) del contador del solicitante tras un cambio como worker."""
    await _add_requester(settings, seeded, seeded.user_id, requester_state)
    before = await _download_version(settings, seeded.user_id)
    await _as_worker(settings, statement, {"j": seeded.job_id})
    return before, await _download_version(settings, seeded.user_id)


_NON_TERMINAL_CHANGE = "UPDATE acquisition_job SET state = 'downloading' WHERE id = :j"
_TERMINAL_CHANGES = [
    pytest.param("UPDATE acquisition_job SET state = 'cancelled' WHERE id = :j", id="cancelled"),
    pytest.param(
        "UPDATE acquisition_job SET state = 'failed', failure_class = 'not_found', "
        "failure_reason = 'dvt' WHERE id = :j",
        id="failed",
    ),
]


async def test_solicitante_paused_no_sube_con_un_cambio_no_terminal(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    try:
        before, after = await _versions_after_job_change(
            test_db_env, seeded, "paused", _NON_TERMINAL_CHANGE
        )
        assert after == before
    finally:
        await _unseed(test_db_env, seeded)


@pytest.mark.parametrize("terminal_change", _TERMINAL_CHANGES)
async def test_solicitante_paused_sube_en_uno_al_pasar_a_terminal(
    test_db_env: Settings, terminal_change: str
) -> None:
    seeded = await _seed_job(test_db_env)
    try:
        before, after = await _versions_after_job_change(
            test_db_env, seeded, "paused", terminal_change
        )
        assert after == before + 1
    finally:
        await _unseed(test_db_env, seeded)


@pytest.mark.parametrize(
    "change",
    [pytest.param(_NON_TERMINAL_CHANGE, id="no-terminal"), *_TERMINAL_CHANGES],
)
async def test_solicitante_fulfilled_no_sube_con_ningun_cambio_de_estado(
    test_db_env: Settings, change: str
) -> None:
    seeded = await _seed_job(test_db_env)
    try:
        before, after = await _versions_after_job_change(test_db_env, seeded, "fulfilled", change)
        assert after == before
    finally:
        await _unseed(test_db_env, seeded)


async def test_borrar_un_lote_con_items_sube_una_vez_y_el_disparador_de_items_no_falla(
    test_db_env: Settings,
) -> None:
    """Los items caen en CASCADE (0032: `bulk_id` ON DELETE CASCADE). Sus disparadores
    diferidos corren al confirmar, cuando la solicitud ya no existe: no hacen nada.
    Solo cuenta el disparador de la solicitud, asi que el dueno sube exactamente 1."""
    owner = await _add_user(test_db_env, "bulkdel")
    bulk_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, "
        "item_count) VALUES (:b, :u, 'playlist', 'pdel', 'active', 3)",
        {"b": bulk_id, "u": owner},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO bulk_download_item (id, bulk_id, position, external_video_id, state) "
        "SELECT gen_random_uuid(), :b, g, 'vid' || g, 'active' FROM generate_series(1, 3) AS g",
        {"b": bulk_id},
    )
    try:
        before = await _download_version(test_db_env, owner)
        await _owner_execute(
            test_db_env, "DELETE FROM bulk_download_request WHERE id = :b", {"b": bulk_id}
        )
        assert (
            await _owner_scalar(
                test_db_env,
                "SELECT count(*) FROM bulk_download_item WHERE bulk_id = :b",
                {"b": bulk_id},
            )
            == 0
        )
        assert await _download_version(test_db_env, owner) == before + 1
    finally:
        await _drop_users(test_db_env, [owner])


async def test_alta_de_job_sin_solicitantes_confirma_sin_error_y_no_mueve_contadores(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    second_job = uuid.uuid4()
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        total_before = await _owner_scalar(
            test_db_env, "SELECT coalesce(sum(version), 0) FROM user_download_version", {}
        )
        await _owner_execute(
            test_db_env,
            "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, "
            "first_eligible_at) VALUES (:j, :t, 'v-sin-solicitante', 'queued', now(), now())",
            {"j": second_job, "t": seeded.track_id},
        )
        assert await _download_version(test_db_env, seeded.user_id) == before
        assert (
            await _owner_scalar(
                test_db_env, "SELECT coalesce(sum(version), 0) FROM user_download_version", {}
            )
            == total_before
        )
    finally:
        await _owner_execute(
            test_db_env, "DELETE FROM acquisition_job WHERE id = :j", {"j": second_job}
        )
        await _unseed(test_db_env, seeded)
