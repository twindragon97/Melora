"""M14 F-IT3: regresiones de equidad del drenador, interbloqueo de `create_bulk`,
foto de playlist y arrays de Liked, contra PostgreSQL real.

- F2a/F6b: una admisión rechazada por cupo devuelve la unidad de presupuesto y el
  cursor rota al usuario de arranque entre turnos.
- F4: dos lotes con las mismas pistas nuevas en orden cruzado se interbloquean
  (`40P01`); `create_bulk` repite la transacción entera y ambos terminan creados.
- F4: la foto de la playlist se lee en transacción propia y sin bloqueo: la
  previsualización (solo lectura) funciona y el lote no retiene la fila.
- F5: Liked con miles de pistas no revienta los cargadores (`= ANY(:ids)`).
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_service import (
    BulkDownloadService,
    BulkListNotFoundError,
    CreateBulkOutcome,
)
from melora.acquisition.models import BulkSourceKind
from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from tests.support.subject_digest import TEST_KEYRING
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_playlist,
    _insert_tracks,
    _items,
    _owner_execute,
    _owner_rows,
    _requesters,
)
from tests.integration.test_bulk_drainer import _World

pytestmark = pytest.mark.asyncio

_USER_PATTERN = "DELETE FROM app_user WHERE username LIKE 'bulkfit3-%'"
_AUDIT_RESET = "TRUNCATE audit_event"
_PASSWORD = "correcaminos-azul-42"
_LOGIN_PATH = "/api/v1/auth/login"
_STARVATION_USERS = 11
_LIKED_TRACKS = 2000


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _AUDIT_RESET)
    await _owner_execute(test_db_env, _USER_PATTERN)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _AUDIT_RESET)
    await _owner_execute(test_db_env, _USER_PATTERN)


@pytest.fixture
async def world_quota_one(test_db_env: Settings):
    holder = _World(test_db_env, quota=1)
    yield holder
    await holder.dispose()


@pytest.fixture
async def world_unlimited(test_db_env: Settings):
    holder = _World(test_db_env, quota=None)
    yield holder
    await holder.dispose()


async def _insert_user(settings: Settings, suffix: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Bulk', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"bulkfit3-{suffix}",
            "email": f"bulkfit3-{suffix}@example.test",
        },
    )
    return user_id


async def _playlist_bulk(bulk_service: BulkDownloadService, user: uuid.UUID, playlist: uuid.UUID):
    created = await bulk_service.create_bulk(
        user_id=user,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(playlist),
    )
    assert created.outcome is CreateBulkOutcome.CREATED, created
    return created


async def _item_state(settings: Settings, user: uuid.UUID, position: int) -> str:
    rows = await _owner_rows(
        settings,
        "SELECT i.state FROM bulk_download_item i JOIN bulk_download_request b ON b.id = i.bulk_id "
        "WHERE b.user_id = :u AND i.position = :p",
        {"u": user, "p": position},
    )
    assert len(rows) == 1, rows
    return rows[0]["state"]


async def _active_counts(settings: Settings, users: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = await _owner_rows(
        settings,
        "SELECT b.user_id, count(*) AS n FROM bulk_download_item i "
        "JOIN bulk_download_request b ON b.id = i.bulk_id "
        "WHERE i.state = 'active' GROUP BY b.user_id",
    )
    by_user = {row["user_id"]: row["n"] for row in rows}
    return {user: by_user.get(user, 0) for user in users}


# --- 1. Inanición (F2a, F6b) -------------------------------------------------


async def test_r1b_h3_usuarios_con_cupo_lleno_no_dejan_sin_turno_al_siguiente(
    test_db_env: Settings, world_quota_one: _World
) -> None:
    users = [await _insert_user(test_db_env, f"starve-{n}") for n in range(_STARVATION_USERS)]
    creator = world_quota_one.bulk_service()
    for user in users:
        tracks = await _insert_tracks(test_db_env, 2)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        await _playlist_bulk(creator, user, playlist)
    # Cada uno tiene su cupo (1) lleno con el item 0 y el item 1 diferido por cupo.
    for user in users:
        assert await _item_state(test_db_env, user, 0) == "active"
        assert await _item_state(test_db_env, user, 1) == "deferred"

    # Solo el usuario 11, el del lote más nuevo, queda con el cupo libre.
    newest = users[-1]
    await _owner_execute(
        test_db_env,
        "UPDATE acquisition_job SET state = 'available', resulting_asset_id = gen_random_uuid() "
        "WHERE id IN (SELECT i.job_id FROM bulk_download_item i "
        "JOIN bulk_download_request b ON b.id = i.bulk_id "
        "WHERE b.user_id = :u AND i.state = 'active')",
        {"u": newest},
    )

    await world_quota_one.drainer(batch=10).run_turn()

    assert await _item_state(test_db_env, newest, 1) == "active"
    for user in users[:-1]:
        assert await _item_state(test_db_env, user, 1) == "deferred"


async def test_f6b_el_usuario_servido_rota_entre_turnos_sin_repetir_hasta_dar_la_vuelta(
    test_db_env: Settings, world_quota_one: _World, world_unlimited: _World
) -> None:
    users = [await _insert_user(test_db_env, f"rotate-{n}") for n in range(4)]
    creator = world_quota_one.bulk_service()
    for user in users:
        tracks = await _insert_tracks(test_db_env, 4)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        await _playlist_bulk(creator, user, playlist)
    # El drenador no tiene tope: todos los items diferidos son admisibles.
    drainer = world_unlimited.drainer(batch=1)

    served: list[uuid.UUID] = []
    before = await _active_counts(test_db_env, users)
    for _ in users:
        await drainer.run_turn()
        after = await _active_counts(test_db_env, users)
        grown = [user for user in users if after[user] > before[user]]
        assert len(grown) == 1, (before, after)
        served.append(grown[0])
        before = after

    assert len(set(served)) == len(users), served


# --- 2. Interbloqueo (F4) ----------------------------------------------------


class _Gate:
    """Hace que cada servicio, tras su **primera** admisión, espere a que los dos
    hayan hecho la suya: fuerza el cruce X/Y en vez de esperar a que ocurra.
    """

    def __init__(self, parties: int) -> None:
        self._parties = parties
        self._arrived = 0
        self._all_arrived = asyncio.Event()

    def attach(self, acquisition: AcquisitionService) -> None:
        original = acquisition.ensure_playable_on
        used = False

        async def gated(*args, **kwargs):
            nonlocal used
            result = await original(*args, **kwargs)
            if not used:
                used = True
                self._arrived += 1
                if self._arrived >= self._parties:
                    self._all_arrived.set()
                await asyncio.wait_for(self._all_arrived.wait(), timeout=15)
            return result

        acquisition.ensure_playable_on = gated  # type: ignore[method-assign]


async def test_r1a_m1_dos_listas_cruzadas_se_interbloquean_y_ambas_terminan_creadas(
    test_db_env: Settings,
) -> None:
    user_a = await _insert_user(test_db_env, "dead-a")
    user_b = await _insert_user(test_db_env, "dead-b")
    track_x, track_y = await _insert_tracks(test_db_env, 2)
    playlist_a = await _insert_playlist(test_db_env, user_a, [track_x, track_y])
    playlist_b = await _insert_playlist(test_db_env, user_b, [track_y, track_x])

    gate = _Gate(parties=2)
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    engines = []
    try:
        services = []
        for _ in range(2):
            engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
            engines.append(engine)
            acquisition = AcquisitionService(
                engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
            )
            gate.attach(acquisition)
            services.append(
                BulkDownloadService(
                    engine=engine,
                    acquisition=acquisition,
                    catalog=CatalogStore(engine),
                    search_result_daily_cap=100,
                    retry_sleep=record_sleep,
                )
            )
        result_a, result_b = await asyncio.wait_for(
            asyncio.gather(
                _playlist_bulk(services[0], user_a, playlist_a),
                _playlist_bulk(services[1], user_b, playlist_b),
            ),
            timeout=60,
        )
    finally:
        for engine in engines:
            await engine.dispose()

    # El cruce era un interbloqueo real: PostgreSQL mató a una transacción y
    # `create_bulk` la repitió (una espera de reintento registrada).
    assert len(sleeps) == 1, sleeps
    for user, result in ((user_a, result_a), (user_b, result_b)):
        assert result.bulk is not None
        batches = await _owner_rows(
            test_db_env, "SELECT id FROM bulk_download_request WHERE user_id = :u", {"u": user}
        )
        assert len(batches) == 1
        items = await _items(test_db_env, result.bulk.id)
        assert len(items) == 2
        assert {item["track_id"] for item in items} == {track_x, track_y}
        assert len({item["job_id"] for item in items}) == 2
    jobs = await _owner_rows(test_db_env, "SELECT id FROM acquisition_job")
    assert len(jobs) == 2, jobs
    for user in (user_a, user_b):
        requesters = await _requesters(test_db_env, user)
        assert len(requesters) == 2
    per_job = await _owner_rows(
        test_db_env, "SELECT job_id, count(*) AS n FROM job_requester GROUP BY job_id"
    )
    assert [row["n"] for row in per_job] == [2, 2], per_job


# --- 3. Foto de la playlist (F4) ---------------------------------------------


async def test_r1a_m2_previsualizar_una_playlist_funciona_en_transaccion_de_solo_lectura(
    test_db_env: Settings, world_unlimited: _World
) -> None:
    user = await _insert_user(test_db_env, "preview")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks)

    preview = await world_unlimited.bulk_service().preview_bulk(
        user_id=user, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )

    assert preview.total == 3
    assert preview.missing == 3
    assert preview.would_join is False


async def test_r1a_m3_el_lote_no_retiene_la_fila_de_la_playlist_durante_la_admision(
    test_db_env: Settings,
) -> None:
    user = await _insert_user(test_db_env, "nolock")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    acquisition = AcquisitionService(
        engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    service = BulkDownloadService(
        engine=engine, acquisition=acquisition, catalog=CatalogStore(engine), search_result_daily_cap=100
    )
    original = acquisition.ensure_playable_on
    reached = asyncio.Event()
    release = asyncio.Event()
    paused = False

    async def paused_after_first(*args, **kwargs):
        nonlocal paused
        result = await original(*args, **kwargs)
        if not paused:
            paused = True
            reached.set()
            await asyncio.wait_for(release.wait(), timeout=30)
        return result

    acquisition.ensure_playable_on = paused_after_first  # type: ignore[method-assign]
    batch_task = asyncio.create_task(_playlist_bulk(service, user, playlist))
    try:
        await asyncio.wait_for(reached.wait(), timeout=15)
        # El lote está a mitad de admisión, con su transacción abierta.
        await asyncio.wait_for(
            _owner_execute(
                test_db_env,
                "UPDATE playlist SET name = 'renombrada' WHERE id = :p",
                {"p": playlist},
            ),
            timeout=5,
        )
    finally:
        release.set()
        try:
            created = await asyncio.wait_for(batch_task, timeout=30)
        finally:
            await engine.dispose()

    assert created.bulk is not None
    names = await _owner_rows(
        test_db_env, "SELECT name FROM playlist WHERE id = :p", {"p": playlist}
    )
    assert names[0]["name"] == "renombrada"


async def test_la_playlist_de_otro_usuario_no_existe_para_crear_ni_previsualizar(
    test_db_env: Settings, world_unlimited: _World
) -> None:
    owner = await _insert_user(test_db_env, "owner")
    stranger = await _insert_user(test_db_env, "stranger")
    tracks = await _insert_tracks(test_db_env, 2)
    playlist = await _insert_playlist(test_db_env, owner, tracks)
    service = world_unlimited.bulk_service()

    with pytest.raises(BulkListNotFoundError):
        await service.create_bulk(
            user_id=stranger,
            session_id=None,
            source_kind=BulkSourceKind.PLAYLIST,
            source_ref=str(playlist),
        )
    with pytest.raises(BulkListNotFoundError):
        await service.preview_bulk(
            user_id=stranger, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
        )
    batches = await _owner_rows(test_db_env, "SELECT id FROM bulk_download_request")
    assert batches == []


# --- 4. Arrays de Liked (F5) -------------------------------------------------


async def test_r1c_m3_liked_con_dos_mil_pistas_el_resumen_cubre_toda_la_lista(
    test_db_env: Settings,
) -> None:
    app = create_app()
    username = f"bulkfit3-liked-{uuid.uuid4().hex[:8]}"
    user = await create_user(
        test_db_env,
        NewUser(
            username=username,
            email=f"{username}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    await _insert_tracks(test_db_env, _LIKED_TRACKS)
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_like (user_id, track_id, liked_at) "
        "SELECT :u, id, now() FROM track",
        {"u": user},
    )
    liked = await _owner_rows(
        test_db_env, "SELECT count(*) AS n FROM track_like WHERE user_id = :u", {"u": user}
    )
    assert liked[0]["n"] == _LIKED_TRACKS

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login = await client.post(
            _LOGIN_PATH,
            json={"username": username, "password": _PASSWORD, "remember_device": False},
        )
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = await client.get("/api/v1/me/library/tracks?limit=2", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 2
    assert body["download_summary"]["total"] == _LIKED_TRACKS, body["download_summary"]
