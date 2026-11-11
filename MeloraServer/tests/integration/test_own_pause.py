"""M15 S7-IT1: la pausa propia por HTTP contra PostgreSQL real (ADR-0028 §1, §2.5, §6).

Cubre «Pause all» / «Resume all»: solicitudes `active` <-> `paused`, `paused_at`,
`version`, idempotencia sin escritura, la fila idéntica de D-233, la solicitud
nueva durante la pausa (D-234), el drenador que no toca a un pausado y el
despertar al reanudar, y el limitador compartido con `rotate`.

S7-IT2 añade en este mismo fichero rotar, cancelar y la rama `failed`; los
ayudantes de abajo (`_pair`, `_pause`, `_resume`, `_requester_states`, ...) están
pensados para reutilizarse.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from melora.acquisition.models import RequesterOrigin
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_tracks,
    _owner_execute,
    _owner_rows,
    _Services,
)
from tests.integration.test_bulk_downloads_http import (
    _DOWNLOADS,
    _ensure,
    _get,
    _insert_bulk,
    _BULKS,
    _insert_item,
    _make_job_failed,
    _post,
    _rows,
    _set_job,
    _user,
)

from tests.integration.test_rotate import (
    _eff_mismatches,
    _positions,
    _revision,
    _seed_bulk,
)

pytestmark = pytest.mark.asyncio

_PAUSE = f"{_DOWNLOADS}/pause"
_RESUME = f"{_DOWNLOADS}/resume"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


# --- Ayudantes (reutilizables por S7-IT2) --------------------------------------------


def _pause(app, headers):
    return _post(app, headers, _PAUSE)


def _resume(app, headers):
    return _post(app, headers, _RESUME)


async def _requester_states(settings, user, job_id=None) -> dict[str, str]:
    """`job_id -> state` de las solicitudes del usuario (opcionalmente de un solo job)."""
    rows = await _owner_rows(
        settings,
        "SELECT job_id, state FROM job_requester WHERE user_id = :u "
        "AND (CAST(:j AS uuid) IS NULL OR job_id = :j)",
        {"u": user, "j": job_id},
    )
    return {str(r["job_id"]): r["state"] for r in rows}


async def _paused_at(settings, user):
    rows = await _owner_rows(
        settings, "SELECT paused_at FROM user_scheduler_state WHERE user_id = :u", {"u": user}
    )
    assert len(rows) == 1, rows
    return rows[0]["paused_at"]


async def _requester_snapshot(settings, user) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT id, job_id, state, origin FROM job_requester WHERE user_id = :u ORDER BY id",
        {"u": user},
    )


async def _version(app, headers) -> int:
    response = await _get(app, headers, _DOWNLOADS)
    assert response.status_code == 200, response.text
    return response.json()["version"]


class _Pair:
    """Dos usuarios y una pista compartida: un job con dos solicitantes."""

    def __init__(self, user_a, headers_a, user_b, headers_b, track, job):
        self.user_a, self.headers_a = user_a, headers_a
        self.user_b, self.headers_b = user_b, headers_b
        self.track = track
        self.job = job


async def _pair(settings, services, app) -> _Pair:
    user_a, headers_a = await _user(settings, app)
    user_b, headers_b = await _user(settings, app)
    track = (await _insert_tracks(settings, 1))[0]
    job_a = await _ensure(services, user_a, track, "v0")
    job_b = await _ensure(services, user_b, track, "v0")
    assert job_a == job_b
    return _Pair(user_a, headers_a, user_b, headers_b, track, job_a)


def _without_version(body: dict) -> dict:
    return {key: value for key, value in body.items() if key != "version"}


def _row_for(rows: list[dict], track) -> dict:
    found = [row for row in rows if row["track_id"] == str(track)]
    assert len(found) == 1, rows
    return found[0]


# --- 1. Pausar y reanudar -------------------------------------------------------------


async def test_pausar_y_reanudar_mueven_las_solicitudes_paused_at_y_version(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 3)
        jobs = [await _ensure(services, user, t, f"v{i}") for i, t in enumerate(tracks)]
        before = await _version(app, headers)
        assert set((await _requester_states(test_db_env, user)).values()) == {"active"}
        assert await _paused_at(test_db_env, user) is None

        paused = await _pause(app, headers)

        assert paused.status_code == 200, paused.text
        assert paused.json()["paused_by_you"] is True
        assert paused.json()["version"] > before
        states = await _requester_states(test_db_env, user)
        assert states == {str(j): "paused" for j in jobs}
        assert await _paused_at(test_db_env, user) is not None
        assert await _version(app, headers) == paused.json()["version"]

        resumed = await _resume(app, headers)

        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["paused_by_you"] is False
        assert resumed.json()["version"] > paused.json()["version"]
        assert await _requester_states(test_db_env, user) == {str(j): "active" for j in jobs}
        assert await _paused_at(test_db_env, user) is None
        assert await _version(app, headers) == resumed.json()["version"]
    finally:
        await services.dispose()


async def test_repetir_pausar_o_reanudar_no_escribe_y_la_version_no_se_mueve(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        track = (await _insert_tracks(test_db_env, 1))[0]
        await _ensure(services, user, track, "v0")

        # Reanudar sin pausa: nada que escribir.
        snapshot_active = await _requester_snapshot(test_db_env, user)
        version_start = await _version(app, headers)
        idle_resume = await _resume(app, headers)
        assert idle_resume.status_code == 200, idle_resume.text
        assert idle_resume.json() == {"paused_by_you": False, "version": version_start}
        assert await _requester_snapshot(test_db_env, user) == snapshot_active

        first = await _pause(app, headers)
        snapshot_paused = await _requester_snapshot(test_db_env, user)
        paused_at = await _paused_at(test_db_env, user)
        assert first.json()["version"] > version_start

        again = await _pause(app, headers)

        assert again.status_code == 200, again.text
        assert again.json() == first.json()
        assert await _requester_snapshot(test_db_env, user) == snapshot_paused
        assert await _paused_at(test_db_env, user) == paused_at  # no se reescribió `now()`
        assert await _version(app, headers) == first.json()["version"]

        resumed = await _resume(app, headers)
        again_resumed = await _resume(app, headers)
        assert again_resumed.json() == resumed.json()
        assert await _requester_snapshot(test_db_env, user) == snapshot_active
        assert await _version(app, headers) == resumed.json()["version"]
    finally:
        await services.dispose()


async def test_pausar_no_toca_a_otro_usuario(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _pair(test_db_env, services, app)
        version_a = await _version(app, pair.headers_a)

        await _pause(app, pair.headers_b)

        assert await _requester_states(test_db_env, pair.user_a) == {str(pair.job): "active"}
        assert await _paused_at(test_db_env, pair.user_a) is None
        assert await _version(app, pair.headers_a) == version_a
    finally:
        await services.dispose()


# --- 2. La fila «Paused by you» es idéntica sea cual sea el estado real ---------------


async def test_la_fila_del_pausado_es_identica_en_cola_y_en_curso_y_el_otro_ve_downloading(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _pair(test_db_env, services, app)
        assert (await _pause(app, pair.headers_b)).status_code == 200

        queued_rows = _row_for(await _rows(app, pair.headers_b), pair.track)
        queued_plain = await _get(app, pair.headers_b, _DOWNLOADS)
        queued_detail = await _get(app, pair.headers_b, f"{_DOWNLOADS}/{pair.job}")
        assert queued_rows["row_state"] == "queued", queued_rows
        for field in ("phase", "attempt", "progress_seq", "bytes_total", "percent"):
            assert queued_rows[field] is None, (field, queued_rows)
        assert queued_rows["bytes_done"] == 0

        await _set_job(
            test_db_env, pair.job,
            "state = 'downloading', phase = 'fetching'",
        )

        running_rows = _row_for(await _rows(app, pair.headers_b), pair.track)
        running_plain = await _get(app, pair.headers_b, _DOWNLOADS)
        running_detail = await _get(app, pair.headers_b, f"{_DOWNLOADS}/{pair.job}")

        assert running_rows == queued_rows
        assert queued_plain.status_code == running_plain.status_code == 200
        assert _without_version(running_plain.json()) == _without_version(queued_plain.json())
        assert queued_detail.status_code == running_detail.status_code == 200
        assert _without_version(running_detail.json()) == _without_version(queued_detail.json())
        # El otro solicitante del mismo job sí lo ve en curso.
        seen_by_a = _row_for(await _rows(app, pair.headers_a), pair.track)
        assert seen_by_a["row_state"] == "downloading", seen_by_a
    finally:
        await services.dispose()


# --- 3. D-234: la solicitud nueva durante la pausa nace `active` ----------------------


async def test_una_solicitud_nueva_durante_la_pausa_nace_active_por_ensure_y_por_http(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 3)
        paused_job = await _ensure(services, user, tracks[0], "v0")
        await _pause(app, headers)
        assert await _requester_states(test_db_env, user) == {str(paused_job): "paused"}

        _, acquisition = services.make()
        loose = await acquisition.ensure_playable(
            track_id=tracks[1], variant_key="v1", user_id=user, origin=RequesterOrigin.PLAY_CONFIRM,
        )
        assert loose.job_id is not None
        response = await _post(
            app, headers, _DOWNLOADS,
            {"track_id": str(tracks[2]), "variant_key": "v2",
             "origin": RequesterOrigin.EXPLICIT_DOWNLOAD.value},
        )
        assert response.status_code in (200, 201), response.text
        http_job = uuid.UUID(response.json()["download"]["job_id"])

        states = await _requester_states(test_db_env, user)
        assert states[str(paused_job)] == "paused"
        assert states[str(loose.job_id)] == "active"
        assert states[str(http_job)] == "active"
        # La pausa del usuario sigue puesta: lo nuevo no la levanta.
        assert await _paused_at(test_db_env, user) is not None
    finally:
        await services.dispose()


# --- 4. El drenador ------------------------------------------------------------------


async def _seed_due_deferred(settings, user, track) -> uuid.UUID:
    bulk_id = await _insert_bulk(
        settings, user, source_kind="liked", source_ref=f"liked-{uuid.uuid4().hex[:6]}"
    )
    await _insert_item(
        settings, bulk_id, 0, state="deferred", deferred_reason="quota",
        track_id=track, variant_key="v0",
    )
    return bulk_id


async def _item_state(settings, bulk_id) -> str:
    rows = await _owner_rows(
        settings, "SELECT state FROM bulk_download_item WHERE bulk_id = :b", {"b": bulk_id}
    )
    assert len(rows) == 1, rows
    return rows[0]["state"]


async def test_el_drenador_no_admite_lo_diferido_de_un_pausado_hasta_reanudar(
    test_db_env: Settings,
) -> None:
    app = create_app()
    user_b, headers_b = await _user(test_db_env, app)
    user_c, _ = await _user(test_db_env, app)
    tracks = await _insert_tracks(test_db_env, 2)
    bulk_b = await _seed_due_deferred(test_db_env, user_b, tracks[0])
    bulk_c = await _seed_due_deferred(test_db_env, user_c, tracks[1])
    assert (await _pause(app, headers_b)).status_code == 200
    drainer = app.state.bulk_drainer

    held = await drainer.run_turn()

    assert held.lock_skipped is False
    # El control: un usuario sin pausa sí se admite en el mismo turno.
    assert await _item_state(test_db_env, bulk_c) != "deferred"
    assert await _item_state(test_db_env, bulk_b) == "deferred"
    assert await _requester_states(test_db_env, user_b) == {}

    assert (await _resume(app, headers_b)).status_code == 200
    await drainer.run_turn()

    assert await _item_state(test_db_env, bulk_b) != "deferred"
    assert len(await _requester_states(test_db_env, user_b)) == 1


async def test_reanudar_por_http_despierta_al_drenador_solo_si_escribio(
    test_db_env: Settings,
) -> None:
    app = create_app()
    _, headers = await _user(test_db_env, app)
    wakes: list[int] = []
    app.state.bulk_drainer.wake = lambda: wakes.append(1)  # type: ignore[method-assign]

    idle = await _resume(app, headers)  # sin pausa: no escribe
    assert idle.status_code == 200
    assert wakes == []

    await _pause(app, headers)
    assert wakes == []  # pausar no despierta

    await _resume(app, headers)
    assert wakes == [1]

    await _resume(app, headers)  # ya reanudado: idempotente
    assert wakes == [1]


async def test_reanudar_por_http_activa_la_senal_real_del_drenador(
    test_db_env: Settings,
) -> None:
    app = create_app()
    _, headers = await _user(test_db_env, app)
    drainer = app.state.bulk_drainer
    await _pause(app, headers)

    await _resume(app, headers)

    # Si la señal está puesta, la espera vuelve de inmediato (muy por debajo del plazo).
    import asyncio

    started = asyncio.get_running_loop().time()
    await drainer.wait_for_wake(30)
    assert asyncio.get_running_loop().time() - started < 5


# --- 5. Limitador compartido con rotate ----------------------------------------------


async def test_la_peticion_31_en_un_minuto_da_429_mezclando_pausa_reanudar_y_rotate(
    test_db_env: Settings,
) -> None:
    app = create_app()
    _, headers = await _user(test_db_env, app)
    _, headers_other = await _user(test_db_env, app)
    unknown_job = uuid.uuid4()

    statuses: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for index in range(30):
            if index % 3 == 0:
                response = await client.post(_PAUSE, headers=headers)
            elif index % 3 == 1:
                response = await client.post(_RESUME, headers=headers)
            else:
                response = await client.post(
                    f"{_DOWNLOADS}/{unknown_job}/rotate", headers=headers
                )
            statuses.append(response.status_code)
        limited = await client.post(_PAUSE, headers=headers)
        limited_rotate = await client.post(f"{_DOWNLOADS}/{unknown_job}/rotate", headers=headers)
        other_user = await client.post(_PAUSE, headers=headers_other)

    # Las de rotar sobre un job desconocido dan 404, pero cuentan igual en el cupo.
    assert 429 not in statuses, statuses
    assert limited.status_code == 429, limited.text
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited_rotate.status_code == 429
    # El límite es por usuario.
    assert other_user.status_code == 200


# --- S7-IT2 ---------------------------------------------------------------------------
# Rotar y cancelar «Paused by you» (D-233, D3-A-H.1) y la rama `failed` (D-238), contra
# PostgreSQL real. El SQL de D-238 (S7b3) sólo se había probado con dobles.


def _stable(response: httpx.Response) -> tuple[int, dict]:
    """Código y cuerpo sin lo que cambia por petición (`request_id`)."""
    body = {k: v for k, v in response.json().items() if k != "request_id"}
    return response.status_code, body


async def _job_row(settings, job_id) -> dict:
    rows = await _owner_rows(
        settings,
        "SELECT state, failure_reason, attempts FROM acquisition_job WHERE id = :j",
        {"j": job_id},
    )
    assert len(rows) == 1, rows
    return rows[0]


async def _variant_key(settings, job_id) -> str:
    rows = await _owner_rows(
        settings, "SELECT variant_key FROM acquisition_job WHERE id = :j", {"j": job_id}
    )
    return rows[0]["variant_key"]


# --- 6. D-238: pausado sobre un job `failed` -----------------------------------------


async def _paused_b_on_failed_job(settings, services, app) -> _Pair:
    pair = await _pair(settings, services, app)
    assert (await _pause(app, pair.headers_b)).status_code == 200
    await _make_job_failed(settings, pair.job)
    return pair


def _try_again(app, pair, on_failed: str):
    return _post(
        app, pair.headers_b, _DOWNLOADS,
        {"track_id": str(pair.track), "variant_key": "v0",
         "origin": RequesterOrigin.EXPLICIT_DOWNLOAD.value, "on_failed": on_failed},
    )


async def test_el_pausado_sobre_un_job_failed_ve_failed_en_filas_y_en_detalle(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _paused_b_on_failed_job(test_db_env, services, app)

        row_b = _row_for(await _rows(app, pair.headers_b), pair.track)
        detail_b = await _get(app, pair.headers_b, f"{_DOWNLOADS}/{pair.job}")

        assert row_b["row_state"] == "failed", row_b
        assert row_b["failure_reason"] == "el proveedor no la tiene", row_b
        assert detail_b.status_code == 200, detail_b.text
        assert detail_b.json()["state"] == "failed", detail_b.json()
        assert detail_b.json()["failure_reason"] == "el proveedor no la tiene"
        # La pausa no se pierde por ver el fallo.
        assert await _requester_states(test_db_env, pair.user_b) == {str(pair.job): "paused"}
        assert await _paused_at(test_db_env, pair.user_b) is not None
    finally:
        await services.dispose()


async def test_try_again_de_un_pausado_crea_job_nuevo_y_cierra_su_solicitud(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _paused_b_on_failed_job(test_db_env, services, app)
        paused_at = await _paused_at(test_db_env, pair.user_b)
        assert paused_at is not None

        response = await _try_again(app, pair, "retry")

        assert response.status_code in (200, 201), response.text
        # M24c-5: el job viejo se queda failed; B queda con la solicitud vieja cancelada y
        # una activa sobre un job nuevo en queued.
        assert (await _job_row(test_db_env, pair.job))["state"] == "failed"
        states_b = await _requester_states(test_db_env, pair.user_b)
        assert states_b[str(pair.job)] == "cancelled", states_b
        new_jobs = [j for j, state in states_b.items() if state == "active"]
        assert len(new_jobs) == 1, states_b
        assert new_jobs[0] != str(pair.job), states_b
        assert (await _job_row(test_db_env, uuid.UUID(new_jobs[0])))["state"] == "queued"
        # Adjuntarse al job nuevo no levanta la pausa del usuario (D-234).
        assert await _paused_at(test_db_env, pair.user_b) == paused_at
        row_b = _row_for(await _rows(app, pair.headers_b), pair.track)
        assert row_b["row_state"] == "queued", row_b
        # A no se toca.
        assert await _requester_states(test_db_env, pair.user_a) == {str(pair.job): "active"}
    finally:
        await services.dispose()


async def test_try_again_con_skip_no_reactiva_nada(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _paused_b_on_failed_job(test_db_env, services, app)
        job_before = await _job_row(test_db_env, pair.job)
        snapshot_b = await _requester_snapshot(test_db_env, pair.user_b)
        snapshot_a = await _requester_snapshot(test_db_env, pair.user_a)

        response = await _try_again(app, pair, "skip")

        assert response.status_code in (200, 201), response.text
        assert job_before["state"] == "failed"
        assert await _job_row(test_db_env, pair.job) == job_before
        assert await _requester_snapshot(test_db_env, pair.user_b) == snapshot_b
        assert await _requester_snapshot(test_db_env, pair.user_a) == snapshot_a
        assert (await _requester_states(test_db_env, pair.user_b))[str(pair.job)] == "paused"
        row_b = _row_for(await _rows(app, pair.headers_b), pair.track)
        assert row_b["row_state"] == "failed", row_b
    finally:
        await services.dispose()


# --- 7. Rotar una fila «Paused by you» -------------------------------------------------


async def test_rotar_una_fila_pausada_da_el_mismo_409_con_el_job_en_cola_y_en_curso(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        seeded = await _seed_bulk(test_db_env, services, app, 3)
        user_a, _ = await _user(test_db_env, app)
        shared_track = seeded.tracks[0]
        shared_job = seeded.jobs[shared_track]
        variant_key = await _variant_key(test_db_env, shared_job)
        assert await _ensure(services, user_a, shared_track, variant_key) == shared_job
        assert (await _pause(app, seeded.headers)).status_code == 200
        positions = await _positions(test_db_env, seeded.bulk_id)
        revision = await _revision(test_db_env, seeded.bulk_id)
        version = await _version(app, seeded.headers)

        seen: dict[str, list[tuple[int, dict]]] = {}
        for job_state, sql_set in (
            ("queued", "state = 'queued', phase = NULL"),
            ("downloading", "state = 'downloading', phase = 'fetching'"),
        ):
            await _set_job(test_db_env, shared_job, sql_set)
            responses = [
                await _post(app, seeded.headers, f"{_DOWNLOADS}/{shared_job}/rotate"),
                await _post(
                    app, seeded.headers, f"{_DOWNLOADS}/{seeded.jobs[seeded.tracks[1]]}/rotate"
                ),
                await _post(
                    app, seeded.headers, f"{_BULKS}/{seeded.bulk_id}/rotate",
                    {"track_id": str(shared_track)},
                ),
                await _post(
                    app, seeded.headers, f"{_BULKS}/{seeded.bulk_id}/rotate",
                    {"track_id": str(seeded.tracks[1])},
                ),
            ]
            seen[job_state] = [_stable(r) for r in responses]

        for status, body in seen["queued"]:
            assert status == 409, body
            assert body["code"] == "conflict.not_queued", body
        assert seen["downloading"] == seen["queued"]
        # Nada se movió: ni posiciones, ni revision, ni version.
        assert await _positions(test_db_env, seeded.bulk_id) == positions
        assert await _revision(test_db_env, seeded.bulk_id) == revision
        assert await _version(app, seeded.headers) == version
        assert await _eff_mismatches(test_db_env, seeded.bulk_id) == []
    finally:
        await services.dispose()


# --- 8. Cancelar una fila «Paused by you» ----------------------------------------------


async def test_cancelar_una_fila_pausada_responde_igual_con_el_job_en_cola_y_en_curso(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        pair = await _pair(test_db_env, services, app)  # job compartido A + B
        solo_track = (await _insert_tracks(test_db_env, 1))[0]
        solo_job = await _ensure(services, pair.user_b, solo_track, "v0")
        assert solo_job != pair.job
        assert (await _pause(app, pair.headers_b)).status_code == 200
        await _set_job(test_db_env, pair.job, "state = 'downloading', phase = 'fetching'")

        # En cola y B es el único solicitante: el job se cancela.
        queued = await _post(app, pair.headers_b, f"{_DOWNLOADS}/{solo_job}/cancel")
        # En curso para A: el job sigue vivo para A.
        running = await _post(app, pair.headers_b, f"{_DOWNLOADS}/{pair.job}/cancel")

        assert queued.status_code == running.status_code == 200, (queued.text, running.text)
        assert queued.json()["result"] == "cancelled"
        assert _without_version(queued.json()) == _without_version(running.json())
        assert isinstance(queued.json()["version"], int)
        assert isinstance(running.json()["version"], int)
        assert (await _job_row(test_db_env, solo_job))["state"] == "cancelled"
        assert (await _job_row(test_db_env, pair.job))["state"] == "downloading"
        assert await _requester_states(test_db_env, pair.user_a) == {str(pair.job): "active"}
        states_b = await _requester_states(test_db_env, pair.user_b)
        assert states_b == {str(solo_job): "cancelled", str(pair.job): "cancelled"}
        seen_by_a = _row_for(await _rows(app, pair.headers_a), pair.track)
        assert seen_by_a["row_state"] == "downloading", seen_by_a
    finally:
        await services.dispose()
