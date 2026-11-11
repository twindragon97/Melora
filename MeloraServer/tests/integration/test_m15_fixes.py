"""M15 IT-F1: tres arreglos de la revisión final contra PostgreSQL real.

- F2: el drenador relee la pausa propia bajo la clave 5 al admitir.
- F3: cancelar un job suelto cancela también los diferidos de la misma pista (D-237).
- F4: D-239, un `paused` sólo se reactiva con una petición suelta.
"""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition import bulk_store
from melora.acquisition.bulk_drainer import DrainTurnResult
from melora.acquisition.models import RequesterOrigin
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _USER_PATTERN,
    _insert_tracks,
    _insert_user,
    _owner_execute,
    _owner_rows,
    _Services,
)
from tests.integration.test_bulk_drainer import _World as _DrainWorld
from tests.integration.test_scheduler_claim import (  # noqa: F401  (_scheduler es autouse)
    _add_job,
    _attempt_numbers,
    _claim,
    _claimed_job_ids,
    _job_state,
    _owner_run,
    _scheduler,
    _scheduler_row,
    _set_scheduler,
    seed_world,
)
from tests.integration.test_bulk_downloads_http import (
    _DOWNLOADS,
    _ensure,
    _insert_bulk,
    _insert_item,
    _make_job_failed,
    _post,
    _user,
)
from tests.integration.test_own_pause import (
    _item_state,
    _pause,
    _requester_snapshot,
    _requester_states,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)


async def _deferred_bulk(settings, user, track, variant_key: str = "v0") -> uuid.UUID:
    bulk_id = await _insert_bulk(
        settings, user, source_kind="liked", source_ref=f"liked-{uuid.uuid4().hex[:6]}"
    )
    await _insert_item(
        settings, bulk_id, 0, state="deferred", deferred_reason="quota",
        track_id=track, variant_key=variant_key,
    )
    return bulk_id


async def _requester_count(settings, user) -> int:
    return len(await _requester_states(settings, user))


# --- F3 ---------------------------------------------------------------------------------


async def test_cancelar_un_job_suelto_cancela_el_diferido_propio_de_la_misma_pista(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user_a, headers_a = await _user(test_db_env, app)
        user_b, _ = await _user(test_db_env, app)
        track_x, track_y = await _insert_tracks(test_db_env, 2)
        a_x = await _deferred_bulk(test_db_env, user_a, track_x)
        a_y = await _deferred_bulk(test_db_env, user_a, track_y)
        b_x = await _deferred_bulk(test_db_env, user_b, track_x)

        job = await _ensure(services, user_a, track_x, "v0")  # suelta (EXPLICIT_DOWNLOAD)
        response = await _post(app, headers_a, f"{_DOWNLOADS}/{job}/cancel")
        assert response.status_code == 200, response.text

        assert await _item_state(test_db_env, a_x) == "cancelled"
        assert await _item_state(test_db_env, b_x) == "deferred"
        assert await _item_state(test_db_env, a_y) == "deferred"

        # El drenador no vuelve a pedir lo cancelado.
        await app.state.bulk_drainer.run_turn()
        assert await _item_state(test_db_env, a_x) == "cancelled"
        states_a = await _requester_states(test_db_env, user_a)
        assert states_a.get(str(job)) == "cancelled"
    finally:
        await services.dispose()


# --- F4 ---------------------------------------------------------------------------------


async def _paused_requester(settings, services, app):
    user, headers = await _user(settings, app)
    track = (await _insert_tracks(settings, 1))[0]
    job = await _ensure(services, user, track, "v0")
    assert (await _pause(app, headers)).status_code == 200
    assert await _requester_states(settings, user) == {str(job): "paused"}
    return user, headers, track, job


async def test_download_all_sobre_un_paused_lo_deja_paused_sin_escribir(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, _, track, job = await _paused_requester(test_db_env, services, app)
        before = await _requester_snapshot(test_db_env, user)

        _, acquisition = services.make()
        result = await acquisition.ensure_playable(
            track_id=track, variant_key="v0", user_id=user,
            origin=RequesterOrigin.DOWNLOAD_ALL,
        )

        assert result.job_id == job
        assert await _requester_states(test_db_env, user) == {str(job): "paused"}
        assert await _requester_snapshot(test_db_env, user) == before
    finally:
        await services.dispose()


@pytest.mark.parametrize(
    "origin", [RequesterOrigin.EXPLICIT_DOWNLOAD, RequesterOrigin.PLAY_CONFIRM]
)
async def test_una_peticion_suelta_sobre_un_paused_lo_reactiva(
    test_db_env: Settings, origin: RequesterOrigin
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers, track, job = await _paused_requester(test_db_env, services, app)

        if origin is RequesterOrigin.EXPLICIT_DOWNLOAD:
            response = await _post(
                app, headers, _DOWNLOADS,
                {"track_id": str(track), "variant_key": "v0", "origin": origin.value},
            )
            assert response.status_code in (200, 201), response.text
        else:
            _, acquisition = services.make()
            await acquisition.ensure_playable(
                track_id=track, variant_key="v0", user_id=user, origin=origin
            )

        assert await _requester_states(test_db_env, user) == {str(job): "active"}
    finally:
        await services.dispose()


async def test_reintentar_un_failed_de_un_pausado_sigue_reactivando_con_download_all_no(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers, track, job = await _paused_requester(test_db_env, services, app)
        await _make_job_failed(test_db_env, job)
        before = await _requester_snapshot(test_db_env, user)

        # D-239: DOWNLOAD_ALL sobre un paused no hace nada, aunque el job esté failed.
        _, acquisition = services.make()
        await acquisition.ensure_playable(
            track_id=track, variant_key="v0", user_id=user,
            origin=RequesterOrigin.DOWNLOAD_ALL,
        )
        assert await _requester_snapshot(test_db_env, user) == before

        # D-238 + M24c-5: «Try again» (suelta, on_failed=retry) cierra la solicitud vieja
        # sobre el job failed y adjunta al usuario a un job nuevo con solicitud activa.
        response = await _post(
            app, headers, _DOWNLOADS,
            {"track_id": str(track), "variant_key": "v0",
             "origin": RequesterOrigin.EXPLICIT_DOWNLOAD.value, "on_failed": "retry"},
        )
        assert response.status_code in (200, 201), response.text
        states = await _requester_states(test_db_env, user)
        assert states[str(job)] == "cancelled", states
        active_jobs = [j for j, state in states.items() if state == "active"]
        assert len(active_jobs) == 1, states
        assert active_jobs[0] != str(job), states
    finally:
        await services.dispose()


# --- F2 ---------------------------------------------------------------------------------


async def test_pausar_entre_el_listado_y_la_admision_no_admite_lo_diferido(
    test_db_env: Settings,
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    track = (await _insert_tracks(test_db_env, 1))[0]
    bulk_id = await _deferred_bulk(test_db_env, user, track)
    drainer = app.state.bulk_drainer

    async with drainer._engine.connect() as connection:
        from datetime import datetime, timezone

        listed = await bulk_store.list_due_deferred_items(
            connection, now=datetime.now(timezone.utc), per_user_limit=5
        )
    assert [candidate.user_id for candidate in listed] == [user]

    assert (await _pause(app, headers)).status_code == 200
    admitted_quota_full = await drainer._admit_in_own_transaction(listed[0], DrainTurnResult())

    assert admitted_quota_full is False
    assert await _item_state(test_db_env, bulk_id) == "deferred"
    assert await _requester_count(test_db_env, user) == 0
    jobs = await _owner_rows(test_db_env, "SELECT count(*) AS n FROM acquisition_job", {})
    assert jobs[0]["n"] == 0


# --- M-1 ----------------------------------------------------------------------------------


async def test_m1_el_tope_por_usuario_lo_pone_el_portador_y_un_coosolicitante_en_su_tope_tambien_arranca(
    test_db_env: Settings, seed_world
) -> None:
    """Fija el comportamiento actual de M-1 (ADR-0028, «Enmiendas de la implementación
    y de la revisión final»): `melora_claim_jobs` (0037) sólo comprueba el tope por
    usuario de quien aporta la cabeza (el portador). Un job compartido elegido para
    `u` también arranca, y cobra, a un cosolicitante `v` que ya estaba en su tope.
    Si algún día el tope pasa a aplicarse a todos los solicitantes, esta prueba debe
    cambiar con una decisión nueva, no por accidente.
    """
    await _set_scheduler(test_db_env, max_parallel_jobs=2)  # tope por usuario = floor(2 * 0.5) = 1
    world = await seed_world([(0.0, True), (0.0, True)])
    carrier, co_requester = world.user_ids
    job_a = await _add_job(test_db_env, world, {1: "active"}, state="downloading")
    job_b = await _add_job(test_db_env, world, {0: "active", 1: "active"})

    rows = await _claim(test_db_env)

    assert _claimed_job_ids(rows) == [job_b]
    assert await _job_state(test_db_env, job_a) == "downloading"
    assert await _job_state(test_db_env, job_b) == "downloading"
    in_flight = await _owner_run(
        test_db_env,
        "SELECT requester.user_id, count(*) AS n FROM job_requester AS requester "
        "JOIN acquisition_job AS job ON job.id = requester.job_id "
        "WHERE requester.state = 'active' AND job.state IN ('downloading', 'validating') "
        "AND requester.user_id = ANY (:u) GROUP BY requester.user_id",
        {"u": [carrier, co_requester]},
    )
    assert {row.user_id: row.n for row in in_flight} == {carrier: 1, co_requester: 2}
    assert (await _scheduler_row(test_db_env, carrier))[:2] == (1.0, 1)
    assert (await _scheduler_row(test_db_env, co_requester))[:2] == (1.0, 1)
    assert await _attempt_numbers(test_db_env, job_b) == [1]


# --- F5 -----------------------------------------------------------------------------------


async def test_f5_el_drenador_admite_por_position_y_a_igualdad_el_lote_mas_reciente(
    test_db_env: Settings,
) -> None:
    """ADR-0028 §5.2 con `batch=1`: la ventana SQL de `list_due_deferred_items`
    (no el reordenado de Python) decide qué item de cada turno se admite.
    """
    holder = _DrainWorld(test_db_env, quota=None)
    try:
        user = await _insert_user(test_db_env, "f5")
        tracks = await _insert_tracks(test_db_env, 4)
        older, newer = [
            await _insert_bulk(test_db_env, user, source_kind="liked", source_ref=f"f5-{name}")
            for name in ("older", "newer")
        ]
        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_request SET created_at = now() - make_interval(hours => :h) "
            "WHERE id = :b",
            {"h": 2, "b": older},
        )
        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_request SET created_at = now() - make_interval(hours => :h) "
            "WHERE id = :b",
            {"h": 1, "b": newer},
        )
        # Se insertan en el orden contrario al esperado para que no lo dé el azar.
        for bulk_id, offset in ((older, 0), (newer, 2)):
            for position in (0, 1):
                await _insert_item(
                    test_db_env, bulk_id, position, state="deferred", deferred_reason="quota",
                    track_id=tracks[offset + position], variant_key=f"v{offset + position}",
                )

        for _ in range(4):
            result = await holder.drainer(batch=1).run_turn()
            assert result.admitted == 1

        admitted = await _owner_rows(
            test_db_env,
            "SELECT item.bulk_id, item.position FROM bulk_download_item AS item "
            "JOIN job_requester AS requester ON requester.job_id = item.job_id "
            "ORDER BY requester.requested_at",
            {},
        )
        label = {older: "older", newer: "newer"}
        assert [(label[row["bulk_id"]], row["position"]) for row in admitted] == [
            ("newer", 0), ("older", 0), ("newer", 1), ("older", 1),
        ]
    finally:
        await holder.dispose()
