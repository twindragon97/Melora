"""M15 S8-IT: `queue_position`, `queue_wait` y el orden por proyección contra PostgreSQL real
(ADR-0028 §5.2 y §6; docs/specifications/m15-queue.md, S8-IT).

`read_instance_wait_state` (store.py) sólo se había ejecutado dentro de la suite
entera: aquí cada peldaño de `queue_wait` se fija con el propietario sobre
`acquisition_scheduler` y se lee por HTTP. Los estados raros (solicitud pausada
con el job en cola o en curso por otro usuario, diferido) se siembran con SQL del
propietario.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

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
    _insert_item,
    _post,
    _rows,
    _set_job,
    _user,
)
from tests.integration.test_rotate import _revision, _rotate_bulk, _seed_bulk

pytestmark = pytest.mark.asyncio

_DOWNLOADING = "state = 'downloading', phase = 'fetching'"
_SCHEDULER_COLUMNS = (
    "admin_paused_at", "brake_level", "brake_until", "last_signal_at",
    "brake_decay_s", "max_parallel_jobs", "per_user_slot_share",
)
_NEUTRAL_SCHEDULER = (
    "UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL, brake_level = 0, "
    "brake_until = NULL, last_signal_at = NULL, brake_decay_s = 3600, "
    "max_parallel_jobs = 2, per_user_slot_share = 0.5 WHERE id = 1"
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    """Trunca y deja el planificador neutro; al terminar restaura lo que había."""
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    original = (
        await _owner_rows(
            test_db_env,
            "SELECT " + ", ".join(_SCHEDULER_COLUMNS) + " FROM acquisition_scheduler WHERE id = 1",
        )
    )[0]
    await _owner_execute(test_db_env, _NEUTRAL_SCHEDULER)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE acquisition_scheduler SET "
                    + ", ".join(f"{name} = :{name}" for name in _SCHEDULER_COLUMNS)
                    + " WHERE id = 1"
                ),
                dict(original),
            )
    finally:
        await engine.dispose()


async def _scheduler(settings: Settings, assignments: str) -> None:
    await _owner_execute(
        settings, f"UPDATE acquisition_scheduler SET {assignments} WHERE id = 1"
    )


async def _pause_request(settings: Settings, user, job_id) -> None:
    """Solicitud `paused` de un solo job (sin `paused_at`), que es lo que ve el usuario
    como «Paused by you» mientras el resto de sus filas sigue numerado."""
    await _owner_execute(
        settings,
        "UPDATE job_requester SET state = 'paused' WHERE user_id = :u AND job_id = :j",
        {"u": user, "j": job_id},
    )


def _by_track(rows: list[dict]) -> dict[str, dict]:
    result = {row["track_id"]: row for row in rows}
    assert len(result) == len(rows), rows
    return result


def _numbers(rows: list[dict], tracks) -> dict:
    by_track = _by_track(rows)
    return {track: by_track[str(track)]["queue_position"] for track in tracks}


def _waits(rows: list[dict], tracks) -> dict:
    by_track = _by_track(rows)
    return {track: by_track[str(track)]["queue_wait"] for track in tracks}


class _Scenario:
    """Lote de 5 (t0..t4) + suelta + diferida; t3 y t4 «Paused by you»."""

    def __init__(self, s, loose, deferred, other, other_headers):
        self.s = s
        self.loose = loose
        self.deferred = deferred
        self.other = other
        self.other_headers = other_headers


async def _scenario(settings, services, app, *, t3_downloading_for_other: bool) -> _Scenario:
    s = await _seed_bulk(settings, services, app, 5)
    t = s.tracks
    loose, deferred = await _insert_tracks(settings, 2)
    await _ensure(services, s.user, loose, "v0")
    await _insert_item(
        settings, s.bulk_id, 10, state="deferred", deferred_reason="quota",
        track_id=deferred, variant_key="v1",
    )
    other, other_headers = await _user(settings, app)
    await _pause_request(settings, s.user, s.jobs[t[4]])
    await _pause_request(settings, s.user, s.jobs[t[3]])
    if t3_downloading_for_other:
        # El job de t3 lo tiene en curso otro usuario: el job ya no está `queued`.
        await _ensure(services, other, t[3], "v3")
        await _set_job(settings, s.jobs[t[3]], _DOWNLOADING)
    return _Scenario(s, loose, deferred, other, other_headers)


# --- 1. `#n` de punta a punta -----------------------------------------------------------


@pytest.mark.parametrize("t3_downloading_for_other", [False, True])
async def test_queue_position_exacto_y_null_en_paused_by_you_en_cola_o_en_curso(
    test_db_env: Settings, t3_downloading_for_other: bool
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        sc = await _scenario(
            test_db_env, services, app, t3_downloading_for_other=t3_downloading_for_other
        )
        t = sc.s.tracks

        rows = await _rows(app, sc.s.headers)

        # La suelta (rango -1) va primero, luego el lote en su orden y el diferido (posición 10) el último.
        assert _numbers(rows, [sc.loose, t[0], t[1], t[2], sc.deferred]) == {
            sc.loose: 1, t[0]: 2, t[1]: 3, t[2]: 4, sc.deferred: 5,
        }
        by_track = _by_track(rows)
        assert by_track[str(t[3])]["queue_position"] is None
        assert by_track[str(t[4])]["queue_position"] is None
        assert by_track[str(t[3])]["queue_wait"] == "paused_by_you"
        assert by_track[str(t[4])]["queue_wait"] == "paused_by_you"
        # Las filas numeradas salen en el orden de su número.
        numbered = [r["queue_position"] for r in rows if r["queue_position"] is not None]
        assert numbered == [1, 2, 3, 4, 5]
        assert by_track[str(t[0])]["reprioritizable"] is True
        assert by_track[str(sc.loose)]["reprioritizable"] is False
        assert by_track[str(sc.deferred)]["reprioritizable"] is True
        assert by_track[str(t[3])]["reprioritizable"] is False
    finally:
        await services.dispose()


async def test_rotar_cambia_los_numeros_y_sube_la_revision_del_lote(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        sc = await _scenario(test_db_env, services, app, t3_downloading_for_other=False)
        s, t = sc.s, sc.s.tracks
        revision_before = await _revision(test_db_env, s.bulk_id)

        response = await _rotate_bulk(app, s, t[2])

        assert response.status_code == 200, response.text
        assert response.json()["revision"] == revision_before + 1
        assert await _revision(test_db_env, s.bulk_id) == revision_before + 1
        rows = await _rows(app, s.headers)
        # Q = {t0, t1, t2, diferido (quota)} en las posiciones {0, 1, 2, 10}: la rotada pasa
        # delante y el diferido (que está en Q) sube a la segunda posición de Q.
        # La suelta (fuera de Q) y las pausadas no se mueven.
        assert _numbers(rows, [sc.loose, t[2], sc.deferred, t[0], t[1]]) == {
            sc.loose: 1, t[2]: 2, sc.deferred: 3, t[0]: 4, t[1]: 5,
        }
        by_track = _by_track(rows)
        assert by_track[str(t[3])]["queue_position"] is None
        assert by_track[str(t[4])]["queue_position"] is None
    finally:
        await services.dispose()


# --- 2. `queue_wait`, peldaño a peldaño ---------------------------------------------------


async def _two_queued(settings, services, app):
    user, headers = await _user(settings, app)
    tracks = await _insert_tracks(settings, 3)
    jobs = [await _ensure(services, user, track, f"v{i}") for i, track in enumerate(tracks)]
    return user, headers, tracks, jobs


async def test_sin_nada_que_frene_la_fila_en_cola_espera_su_turno_y_la_que_no_esta_en_cola_null(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        _, headers, tracks, jobs = await _two_queued(test_db_env, services, app)
        await _set_job(test_db_env, jobs[2], _DOWNLOADING)
        # 1 en curso con tope por usuario = floor(2 * 0.5) = 1: ya está en su límite.
        await _scheduler(test_db_env, "per_user_slot_share = 1")

        rows = await _rows(app, headers)

        assert _waits(rows, tracks) == {tracks[0]: "waiting_turn", tracks[1]: "waiting_turn", tracks[2]: None}
    finally:
        await services.dispose()


async def test_pausa_de_instancia_freno_y_recuperacion_cada_uno_en_su_peldano(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        _, headers, tracks, _ = await _two_queued(test_db_env, services, app)

        async def seen() -> set:
            return set(_waits(await _rows(app, headers), tracks).values())

        assert await seen() == {"waiting_turn"}

        await _scheduler(test_db_env, "admin_paused_at = now()")
        assert await seen() == {"paused_by_admin"}
        await _scheduler(test_db_env, "admin_paused_at = NULL, admin_paused_by = NULL")
        assert await seen() == {"waiting_turn"}

        await _scheduler(test_db_env, "brake_level = 1, brake_until = now() + interval '1 hour'")
        assert await seen() == {"slowed_down"}

        # Freno terminado hace un minuto, escalada vigente: «de uno en uno».
        await _scheduler(
            test_db_env,
            "brake_until = now() - interval '1 minute', last_signal_at = now() - interval '1 minute'",
        )
        assert await seen() == {"one_at_a_time"}

        # Olvido perezoso: pasó `brake_decay_s` desde el freno y la última señal.
        await _scheduler(
            test_db_env,
            "brake_until = now() - interval '2 hours', last_signal_at = now() - interval '2 hours'",
        )
        assert await seen() == {"waiting_turn"}
        # `greatest(brake_until, last_signal_at)`: una señal reciente aplaza el olvido.
        await _scheduler(test_db_env, "last_signal_at = now() - interval '1 minute'")
        assert await seen() == {"one_at_a_time"}
    finally:
        await services.dispose()


async def test_un_peldano_alto_gana_a_los_de_debajo(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers, tracks, jobs = await _two_queued(test_db_env, services, app)
        # Un job en curso propio => también `your_limit` en cuanto no haya nada más alto.
        await _set_job(test_db_env, jobs[2], _DOWNLOADING)
        queued = tracks[:2]

        async def seen() -> set:
            return set(_waits(await _rows(app, headers), queued).values())

        assert await seen() == {"your_limit"}
        await _scheduler(test_db_env, "brake_level = 1, brake_until = now() + interval '1 hour'")
        assert await seen() == {"slowed_down"}
        await _scheduler(test_db_env, "admin_paused_at = now()")
        assert await seen() == {"paused_by_admin"}

        # «Paused by you» gana a todo, también con la instancia en pausa y el freno puesto.
        paused = await _post(app, headers, f"{_DOWNLOADS}/pause")
        assert paused.status_code == 200, paused.text
        assert await seen() == {"paused_by_you"}
    finally:
        await services.dispose()


async def test_your_limit_cuenta_sus_jobs_en_curso_con_el_tope_max_1_floor(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers, tracks, jobs = await _two_queued(test_db_env, services, app)
        other, other_headers = await _user(test_db_env, app)
        (foreign,) = await _insert_tracks(test_db_env, 1)
        foreign_job = await _ensure(services, other, foreign, "v0")
        await _set_job(test_db_env, foreign_job, _DOWNLOADING)
        queued = tracks[:2]

        async def seen() -> set:
            return set(_waits(await _rows(app, headers), queued).values())

        # Sólo hay un job ajeno en curso: no cuenta para este usuario.
        assert await seen() == {"waiting_turn"}

        await _set_job(test_db_env, jobs[2], _DOWNLOADING)
        # max 2, cuota 0.5 => tope 1; 1 en curso => en su límite.
        assert await seen() == {"your_limit"}
        # max 3, cuota 0.5 => floor(1.5) = 1: sigue en su límite.
        await _scheduler(test_db_env, "max_parallel_jobs = 3")
        assert await seen() == {"your_limit"}
        # max 4 => tope 2 y 1 en curso: aún hay hueco.
        await _scheduler(test_db_env, "max_parallel_jobs = 4")
        assert await seen() == {"waiting_turn"}
        # Con 2 en curso vuelve al límite; el tope nunca baja de 1 (cuota 0.1 => max(1, 0)).
        await _set_job(test_db_env, jobs[1], _DOWNLOADING)
        assert _waits(await _rows(app, headers), [tracks[0]]) == {tracks[0]: "your_limit"}
        await _scheduler(test_db_env, "max_parallel_jobs = 2, per_user_slot_share = 0.1")
        rows = await _rows(app, headers)
        assert _waits(rows, [tracks[0]]) == {tracks[0]: "your_limit"}
        assert _waits(rows, [tracks[1]]) == {tracks[1]: None}
    finally:
        await services.dispose()


async def test_la_diferida_dice_deferred_aunque_la_instancia_este_en_pausa_y_paused_by_you_la_gana(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 2)
        (deferred,) = await _insert_tracks(test_db_env, 1)
        await _insert_item(
            test_db_env, s.bulk_id, 10, state="deferred", deferred_reason="quota",
            track_id=deferred, variant_key="v0",
        )
        await _scheduler(test_db_env, "admin_paused_at = now()")

        rows = await _rows(app, s.headers)
        assert _waits(rows, [deferred, s.tracks[0]]) == {
            deferred: "deferred", s.tracks[0]: "paused_by_admin",
        }

        paused = await _post(app, s.headers, f"{_DOWNLOADS}/pause")
        assert paused.status_code == 200, paused.text
        rows = await _rows(app, s.headers)
        by_track = _by_track(rows)
        assert by_track[str(deferred)]["queue_wait"] == "paused_by_you"
        assert by_track[str(deferred)]["queue_position"] is None
        assert by_track[str(s.tracks[0])]["queue_wait"] == "paused_by_you"
    finally:
        await services.dispose()


# --- 3. Orden por proyección y `paused_by_you` de la raíz ----------------------------------


async def test_paused_by_you_conserva_su_hueco_con_el_job_en_cola_o_en_curso_ajeno(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        sc = await _scenario(test_db_env, services, app, t3_downloading_for_other=False)
        t = sc.s.tracks
        before = await _rows(app, sc.s.headers)

        await _ensure(services, sc.other, t[3], "v3")
        await _set_job(test_db_env, sc.s.jobs[t[3]], _DOWNLOADING)
        after = await _rows(app, sc.s.headers)

        def layout(rows):
            return [
                (r["track_id"], r["queue_position"], r["queue_wait"]) for r in rows
            ]

        assert layout(after) == layout(before)
        # Las dos pausadas ocupan los mismos índices de la lista y el resto sale ordenado entre ellas.
        index = {r["track_id"]: i for i, r in enumerate(after)}
        assert index[str(t[3])] == {r["track_id"]: i for i, r in enumerate(before)}[str(t[3])]
        assert after[index[str(t[3])]]["row_state"] == before[index[str(t[3])]]["row_state"]
    finally:
        await services.dispose()


async def test_paused_by_you_de_la_raiz_antes_y_despues_de_pausar_y_reanudar(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        _, headers, tracks, _ = await _two_queued(test_db_env, services, app)

        async def root() -> dict:
            response = await _get(app, headers, f"{_DOWNLOADS}?view=rows")
            assert response.status_code == 200, response.text
            return response.json()

        before = await root()
        assert before["paused_by_you"] is False
        assert all(item["queue_position"] is not None for item in before["items"])

        assert (await _post(app, headers, f"{_DOWNLOADS}/pause")).status_code == 200
        paused = await root()
        assert paused["paused_by_you"] is True
        assert all(item["queue_position"] is None for item in paused["items"])
        assert {item["queue_wait"] for item in paused["items"]} == {"paused_by_you"}

        assert (await _post(app, headers, f"{_DOWNLOADS}/resume")).status_code == 200
        resumed = await root()
        assert resumed["paused_by_you"] is False
        assert sorted(item["queue_position"] for item in resumed["items"]) == [1, 2, 3]
    finally:
        await services.dispose()
