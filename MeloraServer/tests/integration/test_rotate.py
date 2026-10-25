"""M15 S6-IT: rotación de la cola por HTTP contra PostgreSQL real (ADR-0028 §5.1 y §6).

El SQL de `queue_rotation.py` (`unnest(CAST(... AS uuid[]), ...)`, el
`NOT IN :matching_reasons` expansivo) no se había ejecutado nunca contra una
base: estas pruebas son su primera ejecución. Los lotes se siembran con
`create_bulk` real (items `active` con job `queued`); los estados raros
(`matching`, suelto, ajeno) se ponen con SQL del propietario.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from melora.acquisition.models import BulkSourceKind, RequesterOrigin
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_playlist,
    _insert_tracks,
    _owner_execute,
    _owner_rows,
    _Services,
)
from tests.integration.test_bulk_downloads_http import (
    _BULKS,
    _DOWNLOADS,
    _insert_item,
    _post,
    _get,
    _user,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


class _Seeded:
    def __init__(self, user, headers, bulk_id, tracks, jobs):
        self.user = user
        self.headers = headers
        self.bulk_id = bulk_id
        self.tracks = tracks
        self.jobs = jobs  # track_id -> job_id


async def _seed_bulk(settings, services, app, count=5) -> _Seeded:
    user, headers = await _user(settings, app)
    tracks = await _insert_tracks(settings, count)
    playlist = await _insert_playlist(settings, user, tracks)
    bulk_service, _ = services.make()
    created = await bulk_service.create_bulk(
        user_id=user, session_id=None,
        source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist),
    )
    assert created.bulk is not None
    bulk_id = created.bulk.id
    items = await _items(settings, bulk_id)
    assert [i["track_id"] for i in items] == tracks, items
    assert all(i["state"] == "active" and i["job_id"] is not None for i in items), items
    assert [i["position"] for i in items] == sorted(i["position"] for i in items)
    return _Seeded(user, headers, bulk_id, tracks, {i["track_id"]: i["job_id"] for i in items})


async def _items(settings, bulk_id) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT track_id, job_id, state, position FROM bulk_download_item "
        "WHERE bulk_id = :b ORDER BY position, id",
        {"b": bulk_id},
    )


async def _positions(settings, bulk_id) -> dict:
    return {i["track_id"]: i["position"] for i in await _items(settings, bulk_id)}


async def _revision(settings, bulk_id) -> int:
    rows = await _owner_rows(
        settings, "SELECT revision FROM bulk_download_request WHERE id = :b", {"b": bulk_id}
    )
    return rows[0]["revision"]


async def _version(app, headers) -> int:
    response = await _get(app, headers, _DOWNLOADS)
    assert response.status_code == 200, response.text
    return response.json()["version"]


async def _eff_mismatches(settings, bulk_id) -> list[dict]:
    """Solicitudes del lote cuyo `eff_*` no es la posición de su item (la derivación)."""
    return await _owner_rows(
        settings,
        "SELECT item.track_id, item.position, r.eff_local_rank, r.eff_bulk_id "
        "FROM bulk_download_item item JOIN job_requester r ON r.job_id = item.job_id "
        "JOIN bulk_download_request b ON b.id = item.bulk_id AND b.user_id = r.user_id "
        "WHERE item.bulk_id = :b AND r.state = 'active' AND r.loose_requested_at IS NULL "
        "AND (r.eff_local_rank <> item.position OR r.eff_bulk_id IS DISTINCT FROM item.bulk_id)",
        {"b": bulk_id},
    )


def _rotate_bulk(app, seeded, track_id):
    return _post(
        app, seeded.headers, f"{_BULKS}/{seeded.bulk_id}/rotate", {"track_id": str(track_id)}
    )


def _rotate_row(app, headers, job_id):
    return _post(app, headers, f"{_DOWNLOADS}/{job_id}/rotate")


# --- 1. Rotación contra la base ---------------------------------------------------


async def test_rotar_un_item_del_medio_reasigna_las_posiciones_y_recalcula_eff(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 5)
        t = s.tracks
        before = await _positions(test_db_env, s.bulk_id)
        multiset = sorted(before.values())
        revision_before = await _revision(test_db_env, s.bulk_id)
        version_before = await _version(app, s.headers)
        assert await _eff_mismatches(test_db_env, s.bulk_id) == []

        response = await _rotate_bulk(app, s, t[2])

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        assert sorted(after.values()) == multiset
        # [a, b, x, c, d] -> [x, c, d, a, b]
        order = [track for track, _ in sorted(after.items(), key=lambda kv: kv[1])]
        assert order == [t[2], t[3], t[4], t[0], t[1]]
        assert after[t[2]] == before[t[0]]
        revision_after = await _revision(test_db_env, s.bulk_id)
        assert revision_after == revision_before + 1
        assert response.json()["revision"] == revision_after
        version_after = await _version(app, s.headers)
        assert version_after > version_before
        assert response.json()["version"] <= version_after
        assert response.json()["version"] > version_before
        assert await _eff_mismatches(test_db_env, s.bulk_id) == []
    finally:
        await services.dispose()


async def test_rotar_por_la_fila_de_descargas_equivale_a_rotar_por_el_item(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 4)
        t = s.tracks
        revision_before = await _revision(test_db_env, s.bulk_id)

        response = await _rotate_row(app, s.headers, s.jobs[t[3]])

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        assert [k for k, _ in sorted(after.items(), key=lambda kv: kv[1])] == [
            t[3], t[0], t[1], t[2]
        ]
        assert await _revision(test_db_env, s.bulk_id) == revision_before + 1
        assert response.json()["revision"] == revision_before + 1
        assert await _eff_mismatches(test_db_env, s.bulk_id) == []
    finally:
        await services.dispose()


async def test_lo_que_esta_fuera_de_q_no_se_mueve_y_conserva_su_hueco(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 5)
        t = s.tracks
        # D-243: t[1] en «Matching…» (diferido por identidad) SÍ está en Q; t[3]
        # «Paused by you» (solicitud propia pausada) queda fuera y conserva su hueco (3).
        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_item SET state = 'deferred', deferred_reason = 'identity' "
            "WHERE bulk_id = :b AND track_id = :t",
            {"b": s.bulk_id, "t": t[1]},
        )
        await _owner_execute(
            test_db_env,
            "UPDATE job_requester SET state = 'paused' WHERE user_id = :u AND job_id = :j",
            {"u": s.user, "j": s.jobs[t[3]]},
        )
        before = await _positions(test_db_env, s.bulk_id)

        response = await _rotate_bulk(app, s, t[1])

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        assert after[t[3]] == before[t[3]]
        # Q = [t0, t1, t2, t4] con posiciones {0, 1, 2, 4} -> [t1, t2, t4, t0].
        in_q = sorted(((p, k) for k, p in after.items() if k != t[3]))
        assert [k for _, k in in_q] == [t[1], t[2], t[4], t[0]]
        assert after[t[1]] == min(before.values())
        assert sorted(p for p, _ in in_q) == sorted(before[k] for k in t if k != t[3])
    finally:
        await services.dispose()


# --- 2. Orden de errores ---------------------------------------------------------


async def test_rotar_el_primero_no_escribe_ni_sube_revision_ni_version(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 4)
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)
        version_before = await _version(app, s.headers)

        by_item = await _rotate_bulk(app, s, s.tracks[0])
        by_row = await _rotate_row(app, s.headers, s.jobs[s.tracks[0]])

        assert by_item.status_code == by_row.status_code == 200
        assert await _positions(test_db_env, s.bulk_id) == before
        assert await _revision(test_db_env, s.bulk_id) == revision_before
        assert by_item.json() == by_row.json() == {
            "revision": revision_before, "version": version_before,
        }
        assert await _version(app, s.headers) == version_before
    finally:
        await services.dispose()


async def test_lo_ajeno_da_404_sea_cual_sea_su_estado(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        _, headers_b = await _user(test_db_env, app)
        queued_job = s.jobs[s.tracks[1]]
        running_job = s.jobs[s.tracks[2]]
        failed_job = s.jobs[s.tracks[0]]
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET state = 'downloading', phase = 'fetching' WHERE id = :j",
            {"j": running_job},
        )
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET state = 'failed', failure_class = 'not_found', "
            "failure_reason = 'x', terminal_at = now() WHERE id = :j",
            {"j": failed_job},
        )
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)

        for job in (queued_job, running_job, failed_job, uuid.uuid4()):
            response = await _rotate_row(app, headers_b, job)
            assert response.status_code == 404, (job, response.text)
        by_item = await _post(
            app, headers_b, f"{_BULKS}/{s.bulk_id}/rotate", {"track_id": str(s.tracks[2])}
        )
        assert by_item.status_code == 404, by_item.text
        # Un lote propio cancelado también es 404 por la ruta de lote.
        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_request SET state = 'cancelled' WHERE id = :b",
            {"b": s.bulk_id},
        )
        assert (await _rotate_bulk(app, s, s.tracks[2])).status_code == 404

        assert await _positions(test_db_env, s.bulk_id) == before
        assert await _revision(test_db_env, s.bulk_id) == revision_before
    finally:
        await services.dispose()


async def test_pista_que_no_es_del_lote_da_404(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        response = await _rotate_bulk(app, s, uuid.uuid4())
        assert response.status_code == 404, response.text
    finally:
        await services.dispose()


async def test_una_fila_suelta_da_409_not_in_bulk(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        (track,) = await _insert_tracks(test_db_env, 1)
        _, acquisition = services.make()
        result = await acquisition.ensure_playable(
            track_id=track, variant_key="v0", user_id=user,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
        assert result.job_id is not None

        response = await _rotate_row(app, headers, result.job_id)

        assert response.status_code == 409, response.text
        assert response.json()["code"] == "conflict.not_in_bulk"
    finally:
        await services.dispose()


async def test_matching_rota_por_la_ruta_de_lote_y_queda_la_primera(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        (extra,) = await _insert_tracks(test_db_env, 1)
        await _insert_item(
            test_db_env, s.bulk_id, 10, state="deferred", deferred_reason="identity",
            track_id=extra, variant_key="v0",
        )
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)

        response = await _rotate_bulk(app, s, extra)

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        assert after[extra] == min(before.values())
        assert await _revision(test_db_env, s.bulk_id) == revision_before + 1
    finally:
        await services.dispose()


async def test_paused_by_you_da_409_not_queued_por_la_ruta_de_lote(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        await _owner_execute(
            test_db_env,
            "UPDATE job_requester SET state = 'paused' WHERE user_id = :u AND job_id = :j",
            {"u": s.user, "j": s.jobs[s.tracks[1]]},
        )
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)

        response = await _rotate_bulk(app, s, s.tracks[1])

        assert response.status_code == 409, response.text
        assert response.json()["code"] == "conflict.not_queued"
        assert await _positions(test_db_env, s.bulk_id) == before
        assert await _revision(test_db_env, s.bulk_id) == revision_before
    finally:
        await services.dispose()


# --- 4. D-243: rotar por `external_video_id` --------------------------------------------


async def _external_matching(settings, bulk_id, video_id="vidext1", position=10):
    await _insert_item(
        settings, bulk_id, position, state="deferred", deferred_reason="identity",
        external_video_id=video_id, display_snapshot={"title": "Ext", "artists": ["A"]},
    )


def _rotate_external(app, seeded, video_id):
    return _post(
        app, seeded.headers, f"{_BULKS}/{seeded.bulk_id}/rotate",
        {"external_video_id": video_id},
    )


async def _external_position(settings, bulk_id, video_id) -> int:
    rows = await _owner_rows(
        settings,
        "SELECT position FROM bulk_download_item WHERE bulk_id = :b AND external_video_id = :e",
        {"b": bulk_id, "e": video_id},
    )
    return rows[0]["position"]


async def test_rotar_una_externa_en_matching_por_external_video_id(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        await _external_matching(test_db_env, s.bulk_id)
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)

        response = await _rotate_external(app, s, "vidext1")

        assert response.status_code == 200, response.text
        assert response.json()["revision"] == revision_before + 1
        assert await _revision(test_db_env, s.bulk_id) == revision_before + 1
        assert await _external_position(test_db_env, s.bulk_id, "vidext1") == min(before.values())
        rows = await _get(app, s.headers, f"{_DOWNLOADS}?view=rows")
        external = [r for r in rows.json()["items"] if r["external_video_id"] == "vidext1"]
        assert len(external) == 1
        assert external[0]["row_state"] == "matching"
        assert external[0]["reprioritizable"] is True
        assert external[0]["bulk_id"] == str(s.bulk_id)
        assert external[0]["queue_position"] is None
    finally:
        await services.dispose()


async def test_rotar_exige_exactamente_un_identificador_y_404_si_no_es_del_lote(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        await _external_matching(test_db_env, s.bulk_id)
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)
        url = f"{_BULKS}/{s.bulk_id}/rotate"

        both = await _post(
            app, s.headers, url,
            {"track_id": str(s.tracks[1]), "external_video_id": "vidext1"},
        )
        neither = await _post(app, s.headers, url, {})
        unknown = await _rotate_external(app, s, "no-esta-en-el-lote")

        assert both.status_code == 422, both.text
        assert neither.status_code == 422, neither.text
        assert unknown.status_code == 404, unknown.text
        assert await _positions(test_db_env, s.bulk_id) == before
        assert await _revision(test_db_env, s.bulk_id) == revision_before
        assert await _external_position(test_db_env, s.bulk_id, "vidext1") == 10
    finally:
        await services.dispose()


async def test_un_item_del_lote_pedido_tambien_suelto_da_409_not_queued_y_su_fila_not_in_bulk(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 4)
        t = s.tracks
        _, acquisition = services.make()
        await acquisition.ensure_playable(
            track_id=t[2], variant_key="v2", user_id=s.user,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
        loose = await _owner_rows(
            test_db_env,
            "SELECT loose_requested_at FROM job_requester WHERE job_id = :j AND user_id = :u",
            {"j": s.jobs[t[2]], "u": s.user},
        )
        assert loose[0]["loose_requested_at"] is not None
        before = await _positions(test_db_env, s.bulk_id)
        revision_before = await _revision(test_db_env, s.bulk_id)

        by_item = await _rotate_bulk(app, s, t[2])
        by_row = await _rotate_row(app, s.headers, s.jobs[t[2]])

        assert by_item.status_code == 409 and by_item.json()["code"] == "conflict.not_queued"
        assert by_row.status_code == 409 and by_row.json()["code"] == "conflict.not_in_bulk"
        assert await _positions(test_db_env, s.bulk_id) == before
        assert await _revision(test_db_env, s.bulk_id) == revision_before
    finally:
        await services.dispose()


# --- 3. Limitador -------------------------------------------------------------------


async def test_el_peticion_31_en_un_minuto_da_429_mezclando_las_dos_rutas(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 3)
        _, headers_b = await _user(test_db_env, app)
        first_track, first_job = s.tracks[0], s.jobs[s.tracks[0]]

        statuses = []
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for index in range(30):
                if index % 2 == 0:
                    response = await client.post(
                        f"{_BULKS}/{s.bulk_id}/rotate", headers=s.headers,
                        json={"track_id": str(first_track)},
                    )
                else:
                    response = await client.post(
                        f"{_DOWNLOADS}/{first_job}/rotate", headers=s.headers
                    )
                statuses.append(response.status_code)
            limited = await client.post(
                f"{_DOWNLOADS}/{first_job}/rotate", headers=s.headers
            )
            other_user = await client.post(
                f"{_DOWNLOADS}/{first_job}/rotate", headers=headers_b
            )

        assert statuses == [200] * 30, statuses
        assert limited.status_code == 429, limited.text
        assert limited.json()["code"] == "rate_limited"
        assert int(limited.headers["Retry-After"]) >= 1
        # El límite es por usuario: B sigue pudiendo (y su 404 llega, no un 429).
        assert other_user.status_code == 404
    finally:
        await services.dispose()
