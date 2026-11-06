"""Contador de version de descargas (M19 S1a-IT, ADR-0027 §2): comportamiento real.

`test_migrations.py::test_0033_...` ya cubre relleno, alta a nivel de fila,
existencia de funciones y downgrade. Aqui se prueba lo que solo se ve ejecutando:

- los roles de la aplicacion y del worker no pueden llamar al ayudante ni
  escribir en el contador (la app solo puede borrar, para la cascada);
- los dos caminos de alta (`create_user`, `bootstrap_owner`) dejan su fila;
- varias escrituras de `job_requester` en una transaccion suben el contador una
  sola vez, y el aviso `melora_downloads` llega al confirmar y no antes; un
  `ROLLBACK` ni sube ni avisa.

Los usuarios dados de alta con `create_user` dejan filas de auditoria y no se
pueden borrar: llevan el prefijo `dvc-` y se quedan en `melora_ci`, como en el
resto de pruebas de integracion.
"""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.bootstrap import (
    OWNER_ACCOUNT_EMAIL_ENV,
    OWNER_ACCOUNT_PASSWORD_ENV,
    OWNER_ACCOUNT_USERNAME_ENV,
    bootstrap_owner,
)
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.conftest import isolate_from_real_dotenv
from tests.integration.test_migrations import (
    _as_app,
    _as_worker,
    _assert_permission_denied,
    _assert_worker_permission_denied,
    _download_version,
    _seed_user_artist_track_album,
)
from tests.integration.test_owner_bootstrap import _truncate_identity_tables

_PASSWORD = "una-contraseña-de-prueba-9"
_CHANNEL = "melora_downloads"
_SILENCE_SECONDS = 0.5
_DELIVERY_TIMEOUT_SECONDS = 5.0


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings) -> None:
    await apply_migrations()


async def _owner_execute(settings: Settings, statement: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(statement), params or {})
    finally:
        await engine.dispose()


async def _owner_scalar(settings: Settings, statement: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(statement), params or {})
    finally:
        await engine.dispose()


def _new_account() -> NewUser:
    username = f"dvc-{uuid.uuid4().hex[:10]}"
    return NewUser(
        username=username,
        email=f"{username}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )


# --- 1. Permisos de ejecucion y de escritura -----------------------------------


async def test_ni_la_app_ni_el_worker_pueden_llamar_al_ayudante_de_version(
    test_db_env: Settings,
) -> None:
    user_id = await create_user(test_db_env, _new_account(), TEST_KEYRING)
    call = "SELECT melora_bump_download_version(:u)"

    # El mensaje debe nombrar la FUNCION: si fuera por la tabla, el ayudante (no
    # definer) se habria ejecutado y solo habria fallado el UPDATE interno.
    for run_as in (_as_app, _as_worker):
        with pytest.raises(Exception) as raised:
            await run_as(test_db_env, call, {"u": user_id})
        assert "permission denied for function melora_bump_download_version" in str(raised.value)

    assert await _download_version(test_db_env, user_id) == 0


async def test_la_app_no_inserta_ni_actualiza_el_contador_y_si_lo_borra(
    test_db_env: Settings,
) -> None:
    user_id = await create_user(test_db_env, _new_account(), TEST_KEYRING)

    await _assert_permission_denied(
        test_db_env,
        "INSERT INTO user_download_version (user_id, version) VALUES (:u, 5)",
        {"u": uuid.uuid4()},
    )
    await _assert_permission_denied(
        test_db_env,
        "UPDATE user_download_version SET version = 99 WHERE user_id = :u",
        {"u": user_id},
    )
    await _assert_worker_permission_denied(
        test_db_env, "SELECT version FROM user_download_version WHERE user_id = :u", {"u": user_id}
    )
    assert await _download_version(test_db_env, user_id) == 0

    # DELETE: lo necesita la cascada de borrar un usuario desde la app.
    await _as_app(
        test_db_env, "DELETE FROM user_download_version WHERE user_id = :u", {"u": user_id}
    )
    assert (
        await _owner_scalar(
            test_db_env,
            "SELECT count(*) FROM user_download_version WHERE user_id = :u",
            {"u": user_id},
        )
        == 0
    )


# --- 2. Los dos caminos de alta dejan su fila ----------------------------------


async def test_create_user_y_bootstrap_owner_crean_la_fila_del_contador(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    created_id = await create_user(test_db_env, _new_account(), TEST_KEYRING)
    assert await _download_version(test_db_env, created_id) == 0

    # `bootstrap_owner` solo crea si no hay Owner: se vacian las tablas de
    # identidad igual que hace la bateria del bootstrap (solo `melora_ci`).
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "dvc-owner")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "dvc-owner@example.test")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, _PASSWORD)
    await _truncate_identity_tables(test_db_env)
    try:
        await bootstrap_owner(test_db_env, TEST_KEYRING)
        owner_id = await _owner_scalar(
            test_db_env, "SELECT id FROM app_user WHERE role = 'owner'"
        )
        assert owner_id is not None
        assert await _download_version(test_db_env, owner_id) == 0
    finally:
        await _truncate_identity_tables(test_db_env)


# --- 3. Una transaccion sube una vez; el aviso llega al confirmar --------------


class _Seeded:
    def __init__(self, user_id, artist_id, track_id, album_id, job_id) -> None:
        self.user_id = user_id
        self.artist_id = artist_id
        self.track_id = track_id
        self.album_id = album_id
        self.job_id = job_id


async def _seed_job(settings: Settings) -> _Seeded:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    job_id = uuid.uuid4()
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "tdvc"
            )
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                    "created_at, first_eligible_at) "
                    "VALUES (:j, :t, 'v1', 'queued', now(), now())"
                ),
                {"j": job_id, "t": track_id},
            )
    finally:
        await engine.dispose()
    return _Seeded(user_id, artist_id, track_id, album_id, job_id)


async def _unseed(settings: Settings, seeded: _Seeded) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM job_requester WHERE job_id = :j"), {"j": seeded.job_id}
            )
            await connection.execute(
                text("DELETE FROM acquisition_job WHERE id = :j"), {"j": seeded.job_id}
            )
            await connection.execute(
                text("DELETE FROM app_user WHERE id = :u"), {"u": seeded.user_id}
            )
            await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": seeded.album_id})
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": seeded.artist_id}
            )
            await connection.execute(
                text("DELETE FROM artist WHERE id = :a"), {"a": seeded.artist_id}
            )
    finally:
        await engine.dispose()


async def _write_requesters(connection, seeded: _Seeded) -> None:
    """Tres escrituras sobre `job_requester` del mismo usuario: alta, cambio y borrado."""
    requester_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
            "VALUES (:i, :j, :u, 'explicit_download', 'active')"
        ),
        {"i": requester_id, "j": seeded.job_id, "u": seeded.user_id},
    )
    await connection.execute(
        text("UPDATE job_requester SET state = 'paused' WHERE id = :i"), {"i": requester_id}
    )
    await connection.execute(text("DELETE FROM job_requester WHERE id = :i"), {"i": requester_id})


async def _listen(settings: Settings) -> tuple[asyncpg.Connection, asyncio.Queue]:
    dsn = settings.owner_database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    listener = await asyncpg.connect(dsn)
    received: asyncio.Queue = asyncio.Queue()
    await listener.add_listener(
        _CHANNEL, lambda _conn, _pid, _channel, payload: received.put_nowait(payload)
    )
    return listener, received


async def _drain_for(received: asyncio.Queue, seconds: float) -> list[str]:
    await asyncio.sleep(seconds)
    payloads = []
    while not received.empty():
        payloads.append(received.get_nowait())
    return payloads


async def test_varias_escrituras_en_una_transaccion_suben_una_vez_y_avisan_al_confirmar(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    listener, received = await _listen(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        # El alta del solicitante de la siembra ya pudo avisar: se descarta.
        await _drain_for(received, _SILENCE_SECONDS)

        async with engine.connect() as connection:
            transaction = await connection.begin()
            await _write_requesters(connection, seeded)
            # Sin confirmar: ni contador visible ni aviso.
            assert await _download_version(test_db_env, seeded.user_id) == before
            assert await _drain_for(received, _SILENCE_SECONDS) == []
            await transaction.commit()

        assert await _download_version(test_db_env, seeded.user_id) == before + 1
        payload = await asyncio.wait_for(received.get(), _DELIVERY_TIMEOUT_SECONDS)
        assert payload == ""
        assert await _drain_for(received, _SILENCE_SECONDS) == []
    finally:
        await engine.dispose()
        await listener.close()
        await _unseed(test_db_env, seeded)


async def test_un_rollback_no_sube_el_contador_ni_avisa(test_db_env: Settings) -> None:
    seeded = await _seed_job(test_db_env)
    listener, received = await _listen(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        await _drain_for(received, _SILENCE_SECONDS)

        async with engine.connect() as connection:
            transaction = await connection.begin()
            await _write_requesters(connection, seeded)
            await transaction.rollback()

        assert await _download_version(test_db_env, seeded.user_id) == before
        assert await _drain_for(received, _SILENCE_SECONDS) == []
    finally:
        await engine.dispose()
        await listener.close()
        await _unseed(test_db_env, seeded)


async def test_borrar_al_usuario_mientras_un_escritor_espera_su_commit_no_interbloquea(
    test_db_env: Settings,
) -> None:
    """R2-H1: el borrado de un usuario no toma la clave 10 del contador.

    El escritor ha insertado un `job_requester` del usuario y aun no confirma:
    su alta tiene un bloqueo de clave sobre `app_user`, asi que el borrado espera.
    Si el borrado hubiera tomado ya la clave 10, el escritor la pediria al
    confirmar y ambos se esperarian (interbloqueo o `lock_timeout`).
    """
    seeded = await _seed_job(test_db_env)
    writer_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    deleter_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)

    async def delete_user() -> None:
        async with deleter_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = :u"), {"u": seeded.user_id}
            )

    loop = asyncio.get_running_loop()
    started_at = loop.time()
    try:
        async with writer_engine.connect() as writer:
            transaction = await writer.begin()
            await _write_requesters_insert_only(writer, seeded)

            deleter = asyncio.create_task(delete_user())
            await asyncio.sleep(_SILENCE_SECONDS)
            # El borrado esta esperando al escritor: si ya hubiera acabado, la
            # prueba no estaria ejercitando la carrera.
            assert not deleter.done()

            await transaction.commit()

        await asyncio.wait_for(deleter, _DELIVERY_TIMEOUT_SECONDS)
        assert loop.time() - started_at < 10
        remaining = await _owner_scalar(
            test_db_env, "SELECT count(*) FROM app_user WHERE id = :u", {"u": seeded.user_id}
        )
        assert remaining == 0
    finally:
        await writer_engine.dispose()
        await deleter_engine.dispose()
        await _unseed(test_db_env, seeded)


async def _write_requesters_insert_only(connection, seeded: _Seeded) -> None:
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
            "VALUES (:i, :j, :u, 'explicit_download', 'active')"
        ),
        {"i": uuid.uuid4(), "j": seeded.job_id, "u": seeded.user_id},
    )


async def test_un_memo_dv_lock_fijado_por_el_escritor_no_salta_la_clave_10(
    test_db_env: Settings,
) -> None:
    """H2: el ajuste local `melora.dv_lock` lo puede fijar cualquier rol y no vale de memo.

    Otra conexion tiene la clave 10; el COMMIT del escritor, que ha fijado el
    ajuste antes de escribir, debe esperarla igualmente.
    """
    seeded = await _seed_job(test_db_env)
    holder_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    writer_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        async with holder_engine.connect() as holder:
            holder_tx = await holder.begin()
            await holder.execute(text("SELECT pg_advisory_xact_lock(10, 0)"))

            async with writer_engine.connect() as writer:
                transaction = await writer.begin()
                await writer.execute(text("SELECT set_config('melora.dv_lock', '1', true)"))
                await _write_requesters_insert_only(writer, seeded)

                commit = asyncio.create_task(transaction.commit())
                await asyncio.sleep(_SILENCE_SECONDS)
                assert not commit.done()

                await holder_tx.rollback()
                await asyncio.wait_for(commit, _DELIVERY_TIMEOUT_SECONDS)

        assert await _download_version(test_db_env, seeded.user_id) == before + 1
    finally:
        await holder_engine.dispose()
        await writer_engine.dispose()
        await _unseed(test_db_env, seeded)
