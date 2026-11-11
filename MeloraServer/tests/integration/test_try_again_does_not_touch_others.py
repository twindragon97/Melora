"""El «Try again» de un usuario no toca las filas de los demás (M24c-5 I5b, spec §5.2, §5.2.1, §5.7).

Aplicación real, rol real y PostgreSQL (`melora_ci`); el proveedor es un doble sin red.
Escenario base: A y B piden la misma pista, el job J acaba `failed` (SQL de propietario) y los
dos conservan su fila `active` sobre él. Después A hace «Try again».
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import MAX_ACTIVE_REQUESTS_PER_USER_ENV, Settings
from melora.providers.catalog import SongDetails
from tests.support.subject_digest import TEST_KEYRING

_LOGIN_PATH = "/api/v1/auth/login"
_CLICK_PATH = "/api/v1/me/downloads/search-result"
_PASSWORD = "correcaminos-azul-42"
_VIDEO = "AAAAAAAAAAA"
_OTHER_VIDEO = "BBBBBBBBBBB"

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


class _FakeProvider:
    async def get_song_details(self, video_id: str) -> SongDetails:
        return SongDetails(
            video_id=video_id,
            title=f"Cancion {video_id}",
            author=f"Grupo {video_id}",
            duration_s=200,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
        )

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _rows(settings: Settings, sql: str, params: dict | None = None) -> list:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql), params or {})).all())
    finally:
        await engine.dispose()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@dataclass(frozen=True)
class _Person:
    user_id: uuid.UUID
    headers: dict[str, str]


async def _person(settings: Settings, app: object) -> _Person:
    name = f"user-{uuid.uuid4().hex[:12]}"
    await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER),
        TEST_KEYRING,
    )
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": name, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    (row,) = await _rows(settings, "SELECT id FROM app_user WHERE username = :n", {"n": name})
    return _Person(user_id=row.id, headers=headers)


async def _click(
    app: object, person: _Person, video: str = _VIDEO, **extra: object
) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(
            _CLICK_PATH, json={"video_id": video, **extra}, headers=person.headers
        )


async def _requester_rows(settings: Settings, user_id: uuid.UUID) -> list:
    return await _rows(
        settings,
        "SELECT job_id, state, resolved_at FROM job_requester WHERE user_id = :u "
        "ORDER BY job_id, state",
        {"u": user_id},
    )


async def _version(settings: Settings, user_id: uuid.UUID) -> int:
    (row,) = await _rows(
        settings, "SELECT version FROM user_download_version WHERE user_id = :u", {"u": user_id}
    )
    return row.version


async def _active_count(settings: Settings, user_id: uuid.UUID) -> int:
    """Lo que cuenta la cuota (`store.count_active_requests`), leído con la misma regla."""
    from melora.acquisition import store

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await store.count_active_requests(connection, user_id=user_id)
    finally:
        await engine.dispose()


async def _job_states(settings: Settings) -> dict[uuid.UUID, str]:
    rows = await _rows(settings, "SELECT id, state FROM acquisition_job")
    return {row.id: row.state for row in rows}


@dataclass(frozen=True)
class _Scene:
    app: object
    a: _Person
    b: _Person
    failed_job: uuid.UUID


async def _scene(settings: Settings, *, b_also_wants_other_video: bool = False) -> _Scene:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    a = await _person(settings, app)
    b = await _person(settings, app)
    assert (await _click(app, a)).status_code == 202
    assert (await _click(app, b)).status_code == 202
    if b_also_wants_other_video:
        assert (await _click(app, b, _OTHER_VIDEO)).status_code == 202
    jobs = await _rows(
        settings,
        "SELECT j.id FROM acquisition_job j JOIN track t ON t.id = j.track_id "
        "JOIN job_requester jr ON jr.job_id = j.id WHERE jr.user_id = :a",
        {"a": a.user_id},
    )
    (job_id,) = [row.id for row in jobs]
    await _owner_execute(
        settings,
        "UPDATE acquisition_job SET state = 'failed', attempts = 3, failure_class = 'not_found', "
        "failure_reason = 'sembrado', terminal_at = now() WHERE id = :j",
        {"j": job_id},
    )
    return _Scene(app=app, a=a, b=b, failed_job=job_id)


async def test_las_filas_de_b_sobre_el_fallido_no_se_tocan_cuando_a_reintenta(
    test_db_env: Settings,
) -> None:
    scene = await _scene(test_db_env)
    b_rows_before = await _requester_rows(test_db_env, scene.b.user_id)
    assert [(r.job_id, r.state) for r in b_rows_before] == [(scene.failed_job, "active")]

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    assert await _requester_rows(test_db_env, scene.b.user_id) == b_rows_before
    states = await _job_states(test_db_env)
    assert states[scene.failed_job] == "failed"
    assert len(states) == 2


async def test_el_contador_de_version_de_b_no_sube_y_el_de_a_si(test_db_env: Settings) -> None:
    scene = await _scene(test_db_env)
    a_before = await _version(test_db_env, scene.a.user_id)
    b_before = await _version(test_db_env, scene.b.user_id)

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    assert await _version(test_db_env, scene.b.user_id) == b_before
    assert await _version(test_db_env, scene.a.user_id) > a_before


async def test_la_cuota_de_b_no_cambia_con_el_reintento_de_a(test_db_env: Settings) -> None:
    scene = await _scene(test_db_env, b_also_wants_other_video=True)
    b_before = await _active_count(test_db_env, scene.b.user_id)
    assert b_before == 1  # solo la del otro vídeo: la del job `failed` no cuenta

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    assert await _active_count(test_db_env, scene.b.user_id) == b_before


async def test_a_queda_con_una_sola_fila_viva_en_el_job_nuevo(test_db_env: Settings) -> None:
    scene = await _scene(test_db_env)

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    new_job = uuid.UUID(str(response.json()["download"]["job_id"]))
    assert new_job != scene.failed_job
    rows = await _requester_rows(test_db_env, scene.a.user_id)
    live = [r for r in rows if r.state in ("active", "paused")]
    assert [(r.job_id, r.state) for r in live] == [(new_job, "active")]
    old = [r for r in rows if r.job_id == scene.failed_job]
    assert [r.state for r in old] == ["cancelled"]
    assert old[0].resolved_at is not None


async def test_a_con_filas_vivas_sobre_dos_jobs_fallidos_cierra_las_dos(
    test_db_env: Settings,
) -> None:
    """Dos `failed` de la misma variante son legales (el índice único parcial solo cubre jobs no
    terminales): el cierre del «Try again» alcanza a todas las filas vivas de A, no a una."""
    scene = await _scene(test_db_env)
    (variant,) = await _rows(
        test_db_env,
        "SELECT track_id, variant_key FROM acquisition_job WHERE id = :j",
        {"j": scene.failed_job},
    )
    second_job = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state, attempts, failure_class, "
        "failure_reason, terminal_at) SELECT :n, track_id, variant_key, 'failed', 3, 'not_found', "
        "'sembrado 2', now() - interval '1 hour' FROM acquisition_job WHERE id = :j",
        {"n": second_job, "j": scene.failed_job},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO job_requester (id, job_id, user_id, state, origin) "
        "SELECT gen_random_uuid(), :n, user_id, 'active', origin FROM job_requester "
        "WHERE job_id = :j AND user_id = :a",
        {"n": second_job, "j": scene.failed_job, "a": scene.a.user_id},
    )
    before = await _requester_rows(test_db_env, scene.a.user_id)
    assert {(r.job_id, r.state) for r in before} == {
        (scene.failed_job, "active"),
        (second_job, "active"),
    }
    assert variant.variant_key

    response = await _click(scene.app, scene.a, on_failed="retry")

    assert response.status_code == 202, response.json()
    new_job = uuid.UUID(str(response.json()["download"]["job_id"]))
    assert new_job not in (scene.failed_job, second_job)
    rows = await _requester_rows(test_db_env, scene.a.user_id)
    assert {(r.job_id, r.state) for r in rows} == {
        (scene.failed_job, "cancelled"),
        (second_job, "cancelled"),
        (new_job, "active"),
    }
    assert [r.job_id for r in rows if r.state in ("active", "paused")] == [new_job]


async def test_b_reintenta_con_el_job_de_a_vivo_y_converge_sin_crear_un_tercero(
    test_db_env: Settings,
) -> None:
    scene = await _scene(test_db_env)
    a_response = await _click(scene.app, scene.a, on_failed="retry")
    new_job = uuid.UUID(str(a_response.json()["download"]["job_id"]))

    response = await _click(scene.app, scene.b, on_failed="retry")

    assert response.status_code == 202, response.json()
    assert uuid.UUID(str(response.json()["download"]["job_id"])) == new_job
    assert set(await _job_states(test_db_env)) == {scene.failed_job, new_job}
    rows = await _requester_rows(test_db_env, scene.b.user_id)
    assert {(r.job_id, r.state) for r in rows} == {
        (scene.failed_job, "cancelled"),
        (new_job, "active"),
    }


async def test_b_en_su_cuota_es_rechazado_y_su_fila_vieja_queda_intacta(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(test_db_env, b_also_wants_other_video=True)
    assert (await _click(scene.app, scene.a, on_failed="retry")).status_code == 202
    b_rows_before = await _requester_rows(test_db_env, scene.b.user_id)
    jobs_before = await _job_states(test_db_env)

    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "1")
    limited_app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    response = await _click(limited_app, scene.b, on_failed="retry")

    # `ensure_quota_available` (search_result_click.py:230) lanza
    # `ActiveRequestQuotaExceededError`, que `downloads.py:453` traduce a 429.
    assert response.status_code == 429, response.json()
    assert response.json()["code"] == "too_many_active_requests"
    # La transacción revierte: ni se cierra la fila vieja ni se crea nada.
    assert await _requester_rows(test_db_env, scene.b.user_id) == b_rows_before
    assert await _job_states(test_db_env) == jobs_before


async def test_la_cuota_dentro_de_la_transaccion_revierte_el_cierre_de_la_fila_vieja_de_b(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`POST /me/downloads` no tiene la comprobación previa de la ruta de búsqueda: el rechazo
    sale de `_enforce_quota` dentro de la transacción, que no debe dejar nada a medias."""
    scene = await _scene(test_db_env, b_also_wants_other_video=True)
    assert (await _click(scene.app, scene.a, on_failed="retry")).status_code == 202
    (variant,) = await _rows(
        test_db_env,
        "SELECT t.id AS track_id, j.variant_key FROM acquisition_job j "
        "JOIN track t ON t.id = j.track_id WHERE j.id = :j",
        {"j": scene.failed_job},
    )
    b_rows_before = await _requester_rows(test_db_env, scene.b.user_id)
    jobs_before = await _job_states(test_db_env)

    monkeypatch.setenv(MAX_ACTIVE_REQUESTS_PER_USER_ENV, "1")
    limited_app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    async with _client(limited_app) as client:
        response = await client.post(
            "/api/v1/me/downloads",
            json={
                "track_id": str(variant.track_id),
                "variant_key": variant.variant_key,
                "origin": "play_confirm",
                "on_failed": "retry",
            },
            headers=scene.b.headers,
        )

    assert response.status_code == 429, response.json()
    assert await _requester_rows(test_db_env, scene.b.user_id) == b_rows_before
    assert await _job_states(test_db_env) == jobs_before
