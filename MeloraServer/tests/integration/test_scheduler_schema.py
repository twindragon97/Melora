"""Esquema del planificador de descargas (M15 S1-IT, migracion 0035) contra `melora_ci`.

Lo que solo se ve ejecutando (`docs/specifications/m15-queue.md` §5 S1-IT y §1.1):

- los dos caminos de alta (`create_user`, `bootstrap_owner`) dejan su fila en
  `user_scheduler_state`;
- el relleno de `loose_requested_at` y `eff_*` sobre solicitudes sembradas con la
  base en 0034 (derivacion de §1.6);
- el disparador que suelta `locked_by` y `lease_expires_at` al salir de
  `downloading`/`validating`;
- `paused_at` sube `user_download_version` al confirmar y una sola vez por
  transaccion; cobrar `virtual_time` no la sube;
- D3-A2 + 0068: `melora_app` actualiza `acquisition_job.admin_priority` (desde M24c-7)
  pero no la inserta, ademas del resto de columnas concedidas.

Los usuarios dados de alta con `create_user` dejan filas de auditoria y no se pueden
borrar: llevan el prefijo `uss-` y se quedan en `melora_ci`.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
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
from tests.integration.test_download_version_counter import (
    _owner_execute,
    _owner_scalar,
    _Seeded,
    _seed_job,
    _unseed,
)
from tests.integration.test_migrations import (
    _INSERT_USER_BEFORE_0055_SQL,
    _as_app,
    _as_worker,
    _assert_permission_denied,
    _download_version,
    _seed_user_artist_track_album,
)
from tests.integration.test_owner_bootstrap import _truncate_identity_tables

_PASSWORD = "una-contraseña-de-prueba-9"
_PREVIOUS_REVISION = "0034_download_version_triggers"

# Copia literal de la lista del docstring de 0035: si la migracion cambia, esta
# prueba debe enterarse.
_APP_INSERT_COLUMNS = {"id", "track_id", "variant_key", "state"}
_APP_UPDATE_COLUMNS = {
    "state",
    "attempts",
    "next_attempt_at",
    "failure_class",
    "failure_reason",
    "terminal_at",
    "lease_recoveries",
    "cancel_requested",
    "bytes_done",
    "bytes_total",
    "progress_updated_at",
    "locked_by",
    "lease_expires_at",
    "first_eligible_at",
}


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings) -> None:
    await apply_migrations()


def _new_account() -> NewUser:
    username = f"uss-{uuid.uuid4().hex[:10]}"
    return NewUser(
        username=username,
        email=f"{username}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )


_STATE_ROW = "SELECT count(*) FROM user_scheduler_state WHERE user_id = :u"


# --- 1. Los dos caminos de alta dejan su fila ----------------------------------


async def test_create_user_y_bootstrap_owner_crean_la_fila_de_user_scheduler_state(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    created_id = await create_user(test_db_env, _new_account(), TEST_KEYRING)
    assert await _owner_scalar(test_db_env, _STATE_ROW, {"u": created_id}) == 1
    defaults = await _owner_scalar(
        test_db_env,
        "SELECT virtual_time = 0 AND NOT was_active AND claims_charged = 0 AND paused_at IS NULL "
        "FROM user_scheduler_state WHERE user_id = :u",
        {"u": created_id},
    )
    assert defaults is True

    isolate_from_real_dotenv(monkeypatch, tmp_path)
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "uss-owner")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "uss-owner@example.test")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, _PASSWORD)
    await _truncate_identity_tables(test_db_env)
    try:
        await bootstrap_owner(test_db_env, TEST_KEYRING)
        owner_id = await _owner_scalar(test_db_env, "SELECT id FROM app_user WHERE role = 'owner'")
        assert owner_id is not None
        assert await _owner_scalar(test_db_env, _STATE_ROW, {"u": owner_id}) == 1
    finally:
        await _truncate_identity_tables(test_db_env)


# --- 2. Relleno de loose_requested_at y eff_* ----------------------------------

_T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
_NO_HEAD = (-1, None, None)  # valores por defecto de eff_*


async def _insert_bulk(connection, bulk_id, user_id, ref: str, state: str, created_at) -> None:
    await connection.execute(
        text(
            "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, "
            "item_count, created_at) VALUES (:b, :u, 'playlist', :r, :s, 1, :c)"
        ),
        {"b": bulk_id, "u": user_id, "r": ref, "s": state, "c": created_at},
    )


async def _insert_item(connection, bulk_id, position, track_id, job_id, variant, state) -> None:
    await connection.execute(
        text(
            "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, "
            "job_id, state, deferred_reason) "
            "VALUES (:i, :b, :p, :t, :v, :j, :s, CASE WHEN :s = 'deferred' THEN 'quota' END)"
        ),
        {"i": uuid.uuid4(), "b": bulk_id, "p": position, "t": track_id, "v": variant,
         "j": job_id, "s": state},
    )  # fmt: skip


async def test_el_relleno_de_loose_requested_at_y_eff_sigue_la_derivacion_de_la_spec(
    test_db_env: Settings,
) -> None:
    await downgrade_to(_PREVIOUS_REVISION)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    user_b = uuid.uuid4()
    job_ids = {name: uuid.uuid4() for name in ("j1", "j2", "j3", "j4", "j5", "j6")}
    requester_ids = {name: uuid.uuid4() for name in ("r1", "r2", "r3", "r4", "r5", "r6", "rb")}
    bulk_old, bulk_new, bulk_cancelled = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    created_old = _T0 + dt.timedelta(hours=1)
    created_new = _T0 + dt.timedelta(hours=2)
    requested = {name: _T0 + dt.timedelta(minutes=i) for i, name in enumerate(requester_ids)}
    seeded = None
    try:
        async with engine.begin() as connection:
            seeded = await _seed_user_artist_track_album(connection, "t0035")
            user_a, _, track_id, _ = seeded
            await connection.execute(text(_INSERT_USER_BEFORE_0055_SQL), {"id": user_b, "n": "u35b"})
            for index, job_id in enumerate(job_ids.values(), start=1):
                await connection.execute(
                    text(
                        "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                        "created_at, first_eligible_at) "
                        "VALUES (:j, :t, :v, 'queued', now(), now())"
                    ),
                    {"j": job_id, "t": track_id, "v": f"v{index}"},
                )
            origins = {
                "r1": ("j1", user_a, "download_all"),
                "r2": ("j2", user_a, "playlist_import"),
                "r3": ("j3", user_a, "explicit_download"),
                "r4": ("j4", user_a, "play_confirm"),
                "r5": ("j5", user_a, "download_all"),
                "r6": ("j6", user_a, "admin"),
                "rb": ("j1", user_b, "download_all"),
            }
            for name, (job, user_id, origin) in origins.items():
                await connection.execute(
                    text(
                        "INSERT INTO job_requester (id, job_id, user_id, origin, state, "
                        "requested_at) VALUES (:i, :j, :u, :o, 'active', :r)"
                    ),
                    {"i": requester_ids[name], "j": job_ids[job], "u": user_id, "o": origin,
                     "r": requested[name]},
                )  # fmt: skip
            await _insert_bulk(connection, bulk_old, user_a, "old", "active", created_old)
            await _insert_bulk(connection, bulk_new, user_a, "new", "active", created_new)
            await _insert_bulk(connection, bulk_cancelled, user_a, "gone", "cancelled", created_new)
            # j1: empata en posicion 4 entre dos lotes activos (gana el mas reciente) y
            # tiene ademas un item en un lote cancelado en la posicion 0 (no cuenta).
            await _insert_item(connection, bulk_old, 4, track_id, job_ids["j1"], "v1", "active")
            await _insert_item(connection, bulk_new, 4, track_id, job_ids["j1"], "v1", "deferred")
            await _insert_item(connection, bulk_cancelled, 0, track_id, job_ids["j1"], "v1", "active")
            # j2: el item de la posicion 0 esta `fulfilled` (no cuenta); queda la 7.
            await _insert_item(connection, bulk_old, 0, track_id, job_ids["j2"], "v2", "fulfilled")
            await _insert_item(connection, bulk_new, 7, track_id, job_ids["j2"], "v2", "active")
            # j3 es suelta aunque este en un lote: el relleno no la toca.
            await _insert_item(connection, bulk_old, 1, track_id, job_ids["j3"], "v3", "active")
            # j5: su unico item esta cancelado.
            await _insert_item(connection, bulk_new, 3, track_id, job_ids["j5"], "v5", "cancelled")
            # j6: origen `admin`, no suelta.
            await _insert_item(connection, bulk_new, 2, track_id, job_ids["j6"], "v6", "needs_pick")

        await apply_migrations()  # ejecuta el upgrade de 0035
        assert await _owner_scalar(test_db_env, "SELECT version_num FROM alembic_version") == (
            code_head_revision()
        )

        async with engine.connect() as connection:
            rows = {
                row.id: row
                for row in await connection.execute(
                    text(
                        "SELECT id, eff_local_rank, eff_bulk_created_at, eff_bulk_id, "
                        "loose_requested_at FROM job_requester WHERE id = ANY(:ids)"
                    ),
                    {"ids": list(requester_ids.values())},
                )
            }

        def head(name: str) -> tuple:
            row = rows[requester_ids[name]]
            return (row.eff_local_rank, row.eff_bulk_created_at, row.eff_bulk_id)

        def loose(name: str):
            return rows[requester_ids[name]].loose_requested_at

        assert head("r1") == (4, created_new, bulk_new)
        assert head("r2") == (7, created_new, bulk_new)
        assert head("r3") == _NO_HEAD
        assert head("r4") == _NO_HEAD
        assert head("r5") == _NO_HEAD
        assert head("r6") == (2, created_new, bulk_new)
        assert head("rb") == _NO_HEAD  # los lotes de otro usuario no cuentan

        assert loose("r3") == requested["r3"]
        assert loose("r4") == requested["r4"]
        for name in ("r1", "r2", "r5", "r6", "rb"):
            assert loose(name) is None

        # Los usuarios anteriores a la migracion tambien tienen su fila.
        for user_id in (user_a, user_b):
            assert await _owner_scalar(test_db_env, _STATE_ROW, {"u": user_id}) == 1
    finally:
        await apply_migrations()
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM bulk_download_request WHERE id IN (:a, :b, :c)"),
                {"a": bulk_old, "b": bulk_new, "c": bulk_cancelled},
            )
            await connection.execute(
                text("DELETE FROM job_requester WHERE job_id = ANY(:ids)"),
                {"ids": list(job_ids.values())},
            )
            await connection.execute(
                text("DELETE FROM acquisition_job WHERE id = ANY(:ids)"),
                {"ids": list(job_ids.values())},
            )
            await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_b})
            if seeded:
                user_a, artist_id, _, album_id = seeded
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_a})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await engine.dispose()


# --- 3. El disparador suelta la lease -------------------------------------------


async def _lease(settings: Settings, job_id: uuid.UUID) -> tuple:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT state, locked_by, lease_expires_at FROM acquisition_job WHERE id = :j"),
                    {"j": job_id},
                )
            ).one()
            return tuple(row)
    finally:
        await engine.dispose()


_TAKE_LEASE = (
    "UPDATE acquisition_job SET state = :s, phase = :p, locked_by = 'worker-1', "
    "lease_expires_at = now() + interval '5 minutes' WHERE id = :j"
)


@pytest.mark.parametrize(
    ("leaving_to", "extra_set"),
    [
        ("queued", "phase = NULL"),
        ("cancelled", "phase = NULL, terminal_at = now()"),
    ],
)
async def test_al_salir_de_downloading_o_validating_el_job_no_conserva_la_lease(
    test_db_env: Settings, leaving_to: str, extra_set: str
) -> None:
    seeded: _Seeded = await _seed_job(test_db_env)
    try:
        # Dentro de downloading/validating la lease se conserva.
        await _owner_execute(
            test_db_env, _TAKE_LEASE, {"s": "downloading", "p": "fetching", "j": seeded.job_id}
        )
        state, locked_by, lease = await _lease(test_db_env, seeded.job_id)
        assert (state, locked_by) == ("downloading", "worker-1")
        assert lease is not None
        await _owner_execute(
            test_db_env, _TAKE_LEASE, {"s": "validating", "p": "postprocessing", "j": seeded.job_id}
        )
        state, locked_by, lease = await _lease(test_db_env, seeded.job_id)
        assert (state, locked_by) == ("validating", "worker-1")
        assert lease is not None

        # Fuera de ellos, ni siquiera una escritura explicita de los campos los
        # conserva. Con el propietario: desde la 0038 `melora_worker` no puede
        # escribirlos (lo cubre `test_worker_grants.py`), pero la lease sigue
        # soltandose en la transicion, que es lo que se ve aqui.
        await _owner_execute(
            test_db_env,
            f"UPDATE acquisition_job SET state = :s, {extra_set}, locked_by = 'stale', "
            "lease_expires_at = now() + interval '1 hour' WHERE id = :j",
            {"s": leaving_to, "j": seeded.job_id},
        )
        assert await _lease(test_db_env, seeded.job_id) == (leaving_to, None, None)
    finally:
        await _unseed(test_db_env, seeded)


# --- 4. paused_at sube la version al confirmar, una vez ------------------------

_SET_PAUSED = "UPDATE user_scheduler_state SET paused_at = now() WHERE user_id = :u"
_CLEAR_PAUSED = "UPDATE user_scheduler_state SET paused_at = NULL WHERE user_id = :u"


async def test_paused_at_sube_la_version_al_confirmar_y_una_vez_y_virtual_time_no(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    params = {"u": seeded.user_id}
    version_sql = text("SELECT version FROM user_download_version WHERE user_id = :u")
    try:
        before = await _download_version(test_db_env, seeded.user_id)

        # Tres cambios de paused_at en una transaccion: nada hasta confirmar, +1 al final.
        async with engine.connect() as connection:
            transaction = await connection.begin()
            for statement in (_SET_PAUSED, _CLEAR_PAUSED, _SET_PAUSED):
                await connection.execute(text(statement), params)
            assert (await connection.execute(version_sql, params)).scalar_one() == before
            assert await _download_version(test_db_env, seeded.user_id) == before
            await transaction.commit()
        assert await _download_version(test_db_env, seeded.user_id) == before + 1

        # Cobrar V_u (y el resto de columnas de cobro) no es un cambio visible.
        after_pause = before + 1
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE user_scheduler_state SET virtual_time = virtual_time + 1.5, "
                    "was_active = true, claims_charged = claims_charged + 1 WHERE user_id = :u"
                ),
                params,
            )
        assert await _download_version(test_db_env, seeded.user_id) == after_pause

        # Reescribir el mismo paused_at tampoco.
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE user_scheduler_state SET paused_at = paused_at WHERE user_id = :u"),
                params,
            )
        assert await _download_version(test_db_env, seeded.user_id) == after_pause

        # Cobrar y pausar en la misma transaccion suben una sola vez.
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE user_scheduler_state SET virtual_time = 9 WHERE user_id = :u"), params
            )
            await connection.execute(text(_CLEAR_PAUSED), params)
        assert await _download_version(test_db_env, seeded.user_id) == after_pause + 1

        # Un ROLLBACK no sube.
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text(_SET_PAUSED), params)
            await transaction.rollback()
        assert await _download_version(test_db_env, seeded.user_id) == after_pause + 1

        # `melora_app` puede pausar (su unica columna concedida) y el disparador es
        # definer: sube la version aunque la app no pueda escribir el contador.
        await _as_app(test_db_env, _SET_PAUSED, params)
        assert await _download_version(test_db_env, seeded.user_id) == after_pause + 2
        await _assert_permission_denied(
            test_db_env, "UPDATE user_scheduler_state SET virtual_time = 1 WHERE user_id = :u", params
        )
        await _assert_permission_denied(
            test_db_env, "INSERT INTO user_scheduler_state (user_id) VALUES (:u)", {"u": uuid.uuid4()}
        )
        # La 0067 concede a la app `max_parallel_jobs`, `admin_paused_at` y `admin_paused_by`:
        # el resto de la fila del scheduler sigue sin poder escribirla.
        await _assert_permission_denied(
            test_db_env, "UPDATE acquisition_scheduler SET brake_level = 1"
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE acquisition_scheduler SET per_user_slot_share = 0.5"
        )
        # Y `max_parallel_jobs = 9` ya no falla por permiso sino por el CHECK de 1..4.
        with pytest.raises(Exception) as over_limit:
            await _as_app(test_db_env, "UPDATE acquisition_scheduler SET max_parallel_jobs = 9")
        assert "ck_acquisition_scheduler_max_parallel_jobs" in str(over_limit.value)
        assert "permission denied" not in str(over_limit.value)
        await _as_app(test_db_env, "SELECT 1 FROM acquisition_scheduler")
    finally:
        await engine.dispose()
        await _unseed(test_db_env, seeded)


# --- 5. D3-A2 + 0068: admin_priority se actualiza pero no se inserta desde melora_app ---


async def _app_column_privileges(settings: Settings, privilege: str) -> dict[str, bool]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT attname, has_column_privilege(:role, 'public.acquisition_job', "
                    "attname, :privilege) FROM pg_attribute "
                    "WHERE attrelid = 'public.acquisition_job'::regclass "
                    "AND attnum > 0 AND NOT attisdropped"
                ),
                {"role": settings.db_app.user, "privilege": privilege},
            )
            return {row[0]: row[1] for row in rows}
    finally:
        await engine.dispose()


async def test_melora_app_actualiza_admin_priority_pero_no_la_inserta(
    test_db_env: Settings,
) -> None:
    update = await _app_column_privileges(test_db_env, "UPDATE")
    insert = await _app_column_privileges(test_db_env, "INSERT")
    assert "admin_priority" in update
    assert {column for column, allowed in update.items() if allowed} == (
        _APP_UPDATE_COLUMNS | {"admin_priority"}
    )
    assert {column for column, allowed in insert.items() if allowed} == _APP_INSERT_COLUMNS
    assert update["admin_priority"] is True
    assert insert["admin_priority"] is False

    seeded = await _seed_job(test_db_env)
    new_job = uuid.uuid4()
    try:
        # Escrituras reales: el UPDATE de admin_priority pasa y el INSERT falla por permiso.
        await _as_app(
            test_db_env,
            "UPDATE acquisition_job SET admin_priority = 5 WHERE id = :j",
            {"j": seeded.job_id},
        )
        await _assert_permission_denied(
            test_db_env,
            "INSERT INTO acquisition_job (id, track_id, variant_key, state, admin_priority) "
            "VALUES (:j, :t, 'v-app', 'queued', 5)",
            {"j": new_job, "t": seeded.track_id},
        )
        await _as_app(
            test_db_env,
            "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
            "VALUES (:j, :t, 'v-app', 'queued')",
            {"j": new_job, "t": seeded.track_id},
        )
        await _as_app(
            test_db_env,
            "UPDATE acquisition_job SET attempts = attempts + 1, cancel_requested = true, "
            "locked_by = NULL WHERE id = :j",
            {"j": new_job},
        )
        assert (
            await _owner_scalar(
                test_db_env,
                "SELECT admin_priority IS NULL AND attempts = 1 FROM acquisition_job WHERE id = :j",
                {"j": new_job},
            )
            is True
        )
    finally:
        await _owner_execute(test_db_env, "DELETE FROM acquisition_job WHERE id = :j", {"j": new_job})
        await _unseed(test_db_env, seeded)


# --- 6. R1-B1: CHECK de acquisition_scheduler; SEC-B1: sin DELETE ---------------

_CHECK_VIOLATION = "23514"

# (constraint, sentencia fuera de rango, sentencias en el límite). Cada una se
# ejecuta en su propia transacción que se deshace: la fila única no cambia.
_SCHEDULER_CHECK_CASES = [
    ("ck_acquisition_scheduler_max_parallel_jobs", "max_parallel_jobs = 0", ["max_parallel_jobs = 1"]),
    ("ck_acquisition_scheduler_claim_scan_limit", "claim_scan_limit = 0", ["claim_scan_limit = 1"]),
    (
        "ck_acquisition_scheduler_per_user_slot_share",
        "per_user_slot_share = 1.01",
        ["per_user_slot_share = 0", "per_user_slot_share = 1"],
    ),
    (
        "ck_acquisition_scheduler_admin_priority_max_share",
        "admin_priority_max_share = -0.01",
        ["admin_priority_max_share = 0", "admin_priority_max_share = 1"],
    ),
    (
        "ck_acquisition_scheduler_start_jitter",
        "start_jitter = 1.5",
        ["start_jitter = 0", "start_jitter = 1"],
    ),
    ("ck_acquisition_scheduler_brake_base_s", "brake_base_s = -1", ["brake_base_s = 0"]),
    ("ck_acquisition_scheduler_brake_bot_base_s", "brake_bot_base_s = -1", ["brake_bot_base_s = 0"]),
    ("ck_acquisition_scheduler_brake_max_s", "brake_max_s = -1", ["brake_max_s = 0"]),
    ("ck_acquisition_scheduler_brake_decay_s", "brake_decay_s = -1", ["brake_decay_s = 0"]),
    (
        "ck_acquisition_scheduler_brake_level",
        "brake_level = -1, brake_until = now()",
        ["brake_level = 0"],
    ),
    (
        "ck_acquisition_scheduler_brake_has_end",
        "brake_level = 1, brake_until = NULL",
        ["brake_level = 1, brake_until = now()", "brake_level = 0, brake_until = NULL"],
    ),
]


async def _update_scheduler_rolled_back(settings: Settings, assignment: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text(f"UPDATE acquisition_scheduler SET {assignment} WHERE id = 1"))
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("constraint", "out_of_range", "limits"),
    _SCHEDULER_CHECK_CASES,
    ids=[case[0] for case in _SCHEDULER_CHECK_CASES],
)
async def test_cada_check_de_acquisition_scheduler_rechaza_fuera_de_rango_y_acepta_los_limites(
    test_db_env: Settings, constraint: str, out_of_range: str, limits: list[str]
) -> None:
    with pytest.raises(Exception) as raised:
        await _update_scheduler_rolled_back(test_db_env, out_of_range)
    assert raised.value.orig.sqlstate == _CHECK_VIOLATION
    assert constraint in str(raised.value)
    for limit in limits:
        await _update_scheduler_rolled_back(test_db_env, limit)


async def test_melora_app_solo_tiene_select_y_delete_sobre_user_scheduler_state(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    try:
        privileges = {
            privilege: await _owner_scalar(
                test_db_env,
                "SELECT has_table_privilege(:role, 'public.user_scheduler_state', :privilege)",
                {"role": test_db_env.db_app.user, "privilege": privilege},
            )
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
        }
        # 0065 (M24a-5, borrar usuario) concede DELETE a la app; INSERT y UPDATE siguen denegados.
        assert privileges == {"SELECT": True, "INSERT": False, "UPDATE": False, "DELETE": True}
        await _assert_permission_denied(
            test_db_env,
            "UPDATE user_scheduler_state SET user_id = user_id WHERE user_id = :u",
            {"u": seeded.user_id},
        )
    finally:
        await _unseed(test_db_env, seeded)
