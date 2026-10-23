"""Orden propio de cada usuario (M15 S6a, m15-queue §1.6, ADR-0028 §5.2) contra `melora_ci`.

`eff_*` y `loose_requested_at` de `job_requester` los mantiene la API con un único
cálculo (`store.recompute_effective_rank`); la reclamación (0037) sólo los lee. Aquí se
ejercita contra filas reales, con el mismo `ORDER BY` que usa la reclamación:

- una petición suelta va antes que lo de los lotes y, entre sueltas, por orden de petición;
- entre lotes manda el de menor `position`, y a igualdad el más reciente;
- cancelar un lote devuelve el gobierno al otro lote;
- D-237 con D2-S.3: cancelar una suelta que está en un lote cancela la solicitud y sus
  items sólo en los lotes **del que cancela**; el lote de otro usuario con la misma pista
  no se toca.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import bulk_store, store
from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import AcquisitionService, EnsureOutcome, WithdrawOutcome
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_acquisition_withdraw_sql import (
    _TRUNCATE,
    _insert_artist,
    _insert_user,
    _owner_execute,
    _owner_rows,
)

pytestmark = pytest.mark.asyncio

_T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
_HOUR = timedelta(hours=1)

# El mismo orden que `melora_claim_jobs` (0037) y m15-queue §1.6.
_ORDER_SQL = (
    "SELECT job_id FROM job_requester WHERE user_id = :u AND state = 'active' "
    "ORDER BY eff_local_rank ASC, eff_bulk_created_at DESC NULLS LAST, "
    "eff_bulk_id ASC NULLS FIRST, COALESCE(loose_requested_at, requested_at) ASC, job_id ASC"
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-retirar-%'")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-retirar-%'")


@pytest.fixture
async def app_engine(test_db_env: Settings):
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


async def _seed_job(connection: AsyncConnection, artist_id: uuid.UUID, tag: str) -> uuid.UUID:
    """Un job `queued` con su propia pista (el índice único es por pista y variante)."""
    track_id, job_id = uuid.uuid4(), uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, version_type, explicitness, version_label, "
            "is_official_audio, variant_key, normalizer_version, created_at) "
            "VALUES (:id, :t, :t, :a, 200000, 'original', 'explicit', '', true, 'v1', 1, now())"
        ),
        {"id": track_id, "a": artist_id, "t": tag},
    )
    await connection.execute(
        text(
            "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, "
            "first_eligible_at) VALUES (:j, :t, 'v1', 'queued', now(), now())"
        ),
        {"j": job_id, "t": track_id},
    )
    return job_id


async def _seed_bulk(
    settings: Settings,
    user_id: uuid.UUID,
    ref: str,
    created_at: datetime,
    items: dict[uuid.UUID, int],
) -> uuid.UUID:
    """Un lote activo con un item `active` por job (`items`: job -> position)."""
    bulk_id = uuid.uuid4()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, "
                    "state, item_count, created_at) "
                    "VALUES (:b, :u, 'playlist', :r, 'active', :n, :c)"
                ),
                {"b": bulk_id, "u": user_id, "r": ref, "n": len(items), "c": created_at},
            )
            for job_id, position in items.items():
                await connection.execute(
                    text(
                        "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, "
                        "variant_key, job_id, state) "
                        "SELECT :i, :b, :p, track_id, variant_key, :j, 'active' "
                        "FROM acquisition_job WHERE id = :j"
                    ),
                    {"i": uuid.uuid4(), "b": bulk_id, "p": position, "j": job_id},
                )
    finally:
        await engine.dispose()
    return bulk_id


async def _attach(
    engine: AsyncEngine, user_id: uuid.UUID, job_id: uuid.UUID, origin: RequesterOrigin
) -> None:
    async with engine.begin() as connection:
        await store.lock_active_request_quota(connection, user_id=user_id)
        await store.attach_requester(connection, job_id=job_id, user_id=user_id, origin=origin)


async def _queue_order(settings: Settings, user_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await _owner_rows(settings, _ORDER_SQL, {"u": user_id})
    return [row["job_id"] for row in rows]


async def _rank(settings: Settings, user_id: uuid.UUID, job_id: uuid.UUID) -> tuple:
    (row,) = await _owner_rows(
        settings,
        "SELECT eff_local_rank, eff_bulk_created_at, eff_bulk_id FROM job_requester "
        "WHERE user_id = :u AND job_id = :j AND state = 'active'",
        {"u": user_id, "j": job_id},
    )
    return (row["eff_local_rank"], row["eff_bulk_created_at"], row["eff_bulk_id"])


async def _world(settings: Settings, *tags: str):
    """Un usuario y un job por etiqueta."""
    user_id = await _insert_user(settings, suffix=uuid.uuid4().hex[:8])
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            jobs = [await _seed_job(connection, artist_id, tag) for tag in tags]
    finally:
        await engine.dispose()
    return user_id, jobs


async def test_una_suelta_va_antes_que_lo_de_los_lotes(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (in_bulk, loose) = await _world(test_db_env, "lote", "suelta")
    bulk_id = await _seed_bulk(test_db_env, user_id, "a", _T0, {in_bulk: 0})
    await _attach(app_engine, user_id, in_bulk, RequesterOrigin.DOWNLOAD_ALL)
    await _attach(app_engine, user_id, loose, RequesterOrigin.EXPLICIT_DOWNLOAD)

    assert await _rank(test_db_env, user_id, in_bulk) == (0, _T0, bulk_id)
    assert await _rank(test_db_env, user_id, loose) == (-1, None, None)
    assert await _queue_order(test_db_env, user_id) == [loose, in_bulk]


async def test_entre_sueltas_van_por_orden_de_peticion(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (first, second, third) = await _world(test_db_env, "p1", "p2", "p3")
    await _attach(app_engine, user_id, second, RequesterOrigin.PLAY_CONFIRM)
    await _attach(app_engine, user_id, first, RequesterOrigin.EXPLICIT_DOWNLOAD)
    await _attach(app_engine, user_id, third, RequesterOrigin.EXPLICIT_DOWNLOAD)
    # Volver a pedir la primera pedida no la manda detrás de lo que se pidió en medio.
    await _attach(app_engine, user_id, second, RequesterOrigin.EXPLICIT_DOWNLOAD)

    assert await _queue_order(test_db_env, user_id) == [second, first, third]


async def test_pedir_suelta_una_pista_que_ya_estaba_en_un_lote_la_adelanta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (head, upgraded) = await _world(test_db_env, "cabeza", "mejorada")
    await _seed_bulk(test_db_env, user_id, "a", _T0, {head: 0, upgraded: 5})
    await _attach(app_engine, user_id, head, RequesterOrigin.DOWNLOAD_ALL)
    await _attach(app_engine, user_id, upgraded, RequesterOrigin.DOWNLOAD_ALL)
    assert await _queue_order(test_db_env, user_id) == [head, upgraded]

    await _attach(app_engine, user_id, upgraded, RequesterOrigin.EXPLICIT_DOWNLOAD)

    assert await _rank(test_db_env, user_id, upgraded) == (-1, None, None)
    assert await _queue_order(test_db_env, user_id) == [upgraded, head]


async def test_gobierna_el_lote_de_menor_rango(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (shared,) = await _world(test_db_env, "compartida")
    await _seed_bulk(test_db_env, user_id, "lejos", _T0, {shared: 7})
    bulk_near = await _seed_bulk(test_db_env, user_id, "cerca", _T0 - _HOUR, {shared: 2})
    await _attach(app_engine, user_id, shared, RequesterOrigin.DOWNLOAD_ALL)

    assert await _rank(test_db_env, user_id, shared) == (2, _T0 - _HOUR, bulk_near)


async def test_si_empatan_en_rango_gobierna_el_lote_mas_reciente(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (shared,) = await _world(test_db_env, "empate")
    await _seed_bulk(test_db_env, user_id, "viejo", _T0, {shared: 3})
    bulk_recent = await _seed_bulk(test_db_env, user_id, "nuevo", _T0 + _HOUR, {shared: 3})
    await _attach(app_engine, user_id, shared, RequesterOrigin.DOWNLOAD_ALL)

    assert await _rank(test_db_env, user_id, shared) == (3, _T0 + _HOUR, bulk_recent)


async def test_cancelar_el_lote_que_gobierna_devuelve_el_gobierno_al_otro(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (shared,) = await _world(test_db_env, "relevo")
    bulk_far = await _seed_bulk(test_db_env, user_id, "lejos", _T0, {shared: 7})
    bulk_near = await _seed_bulk(test_db_env, user_id, "cerca", _T0 + _HOUR, {shared: 2})
    await _attach(app_engine, user_id, shared, RequesterOrigin.DOWNLOAD_ALL)
    assert (await _rank(test_db_env, user_id, shared))[2] == bulk_near

    async with app_engine.begin() as connection:
        await store.lock_active_request_quota(connection, user_id=user_id)
        await bulk_store.cancel_bulk_items(connection, user_id=user_id, bulk_id=bulk_near)
        await store.recompute_effective_rank(connection, user_id=user_id, job_ids=[shared])

    assert await _rank(test_db_env, user_id, shared) == (7, _T0, bulk_far)


async def test_cancelar_un_lote_no_retira_lo_que_el_usuario_tambien_pidio_suelto(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (shared,) = await _world(test_db_env, "mixta")
    await _seed_bulk(test_db_env, user_id, "a", _T0, {shared: 0})
    await _attach(app_engine, user_id, shared, RequesterOrigin.DOWNLOAD_ALL)
    await _attach(app_engine, user_id, shared, RequesterOrigin.EXPLICIT_DOWNLOAD)

    async with app_engine.begin() as connection:
        await store.lock_active_request_quota(connection, user_id=user_id)
        withdrew = await store.mark_requester_cancelled(
            connection, job_id=shared, user_id=user_id, only_origin=RequesterOrigin.DOWNLOAD_ALL
        )

    assert withdrew is False
    assert await _queue_order(test_db_env, user_id) == [shared]


async def test_cancelar_una_suelta_que_esta_en_un_lote_no_toca_el_lote_de_otro_usuario(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_a, (shared,) = await _world(test_db_env, "d237")
    user_b = await _insert_user(test_db_env, suffix=uuid.uuid4().hex[:8])
    bulk_a = await _seed_bulk(test_db_env, user_a, "a", _T0, {shared: 0})
    bulk_b = await _seed_bulk(test_db_env, user_b, "b", _T0, {shared: 0})
    await _attach(app_engine, user_a, shared, RequesterOrigin.DOWNLOAD_ALL)
    await _attach(app_engine, user_a, shared, RequesterOrigin.EXPLICIT_DOWNLOAD)
    await _attach(app_engine, user_b, shared, RequesterOrigin.DOWNLOAD_ALL)
    service = AcquisitionService(
        engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )

    outcome = await service.withdraw_request(job_id=shared, user_id=user_a)

    assert outcome is WithdrawOutcome.WITHDRAWN
    item_states = {
        row["bulk_id"]: row["state"]
        for row in await _owner_rows(
            test_db_env,
            "SELECT bulk_id, state FROM bulk_download_item WHERE job_id = :j",
            {"j": shared},
        )
    }
    assert item_states == {bulk_a: "cancelled", bulk_b: "active"}
    requester_states = {
        row["user_id"]: row["state"]
        for row in await _owner_rows(
            test_db_env,
            "SELECT user_id, state FROM job_requester WHERE job_id = :j",
            {"j": shared},
        )
    }
    assert requester_states == {user_a: "cancelled", user_b: "active"}
    (job,) = await _owner_rows(
        test_db_env, "SELECT state FROM acquisition_job WHERE id = :j", {"j": shared}
    )
    assert job["state"] == "queued"
    assert await _rank(test_db_env, user_b, shared) == (0, _T0, bulk_b)


async def test_pedir_suelta_por_ensure_playable_una_pista_de_un_lote_fija_la_marca_y_adelanta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user_id, (head, in_batch) = await _world(test_db_env, "cabeza", "en-lote")
    await _seed_bulk(test_db_env, user_id, "a", _T0, {head: 0, in_batch: 5})
    await _attach(app_engine, user_id, head, RequesterOrigin.DOWNLOAD_ALL)
    await _attach(app_engine, user_id, in_batch, RequesterOrigin.DOWNLOAD_ALL)
    (before,) = await _owner_rows(
        test_db_env,
        "SELECT origin, loose_requested_at, eff_local_rank FROM job_requester "
        "WHERE user_id = :u AND job_id = :j",
        {"u": user_id, "j": in_batch},
    )
    assert before["origin"] == "download_all"
    assert before["loose_requested_at"] is None
    assert before["eff_local_rank"] >= 0
    (job,) = await _owner_rows(
        test_db_env,
        "SELECT track_id, variant_key FROM acquisition_job WHERE id = :j",
        {"j": in_batch},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (gen_random_uuid(), :t, 'vid-s6a2', 'asserted')",
        {"t": job["track_id"]},
    )
    service = AcquisitionService(
        engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )

    async def ask_loose():
        return await service.ensure_playable(
            track_id=job["track_id"],
            variant_key=job["variant_key"],
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )

    async def requester_rows() -> list:
        return await _owner_rows(
            test_db_env,
            "SELECT loose_requested_at, eff_local_rank, eff_bulk_created_at, eff_bulk_id "
            "FROM job_requester WHERE user_id = :u AND job_id = :j",
            {"u": user_id, "j": in_batch},
        )

    result = await ask_loose()

    assert result.outcome is EnsureOutcome.ACCEPTED
    (first,) = await requester_rows()
    assert first["loose_requested_at"] is not None
    assert (
        first["eff_local_rank"],
        first["eff_bulk_created_at"],
        first["eff_bulk_id"],
    ) == (-1, None, None)
    assert await _queue_order(test_db_env, user_id) == [in_batch, head]

    again = await ask_loose()

    assert again.outcome is EnsureOutcome.ACCEPTED
    (second,) = await requester_rows()
    assert second["loose_requested_at"] == first["loose_requested_at"]
