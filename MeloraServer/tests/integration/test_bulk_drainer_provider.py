"""M14 S5-IT (parte b): los pasos de proveedor del `BulkDrainer` contra PostgreSQL real.

El proveedor y la resolución son dobles sin red; el reloj del drenador es falso
y su `sleep` lo adelanta, así que nada duerme de verdad. El tope diario cuenta
filas **reales** de `audit_event` (la hora de la base de datos), por eso las
pruebas lo envejecen con SQL en vez de con el reloj falso.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_drainer import BulkDrainer, BulkDrainSettings
from melora.acquisition.bulk_service import (
    BulkDeferralNotAcknowledgedError,
    BulkDownloadService,
    ExternalBulkTrack,
)
from melora.acquisition.models import BulkSourceKind
from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.catalog.materialization import plan_materialization
from melora.catalog.search_result_materialization import materialize_planned_on
from melora.data.migrate import apply_migrations
from melora.identity.permission_store import PermissionStore
from melora.matching.models import ResolutionState
from melora.matching.service import RequestedResolution
from melora.platform.config import Settings
from melora.providers.catalog import SongDetails
from melora.providers.errors import RateLimited, UpstreamUnavailable
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _USER_PATTERN,
    _insert_tracks,
    _insert_user,
    _owner_execute,
    _owner_rows,
)

pytestmark = pytest.mark.asyncio

_ATV = "MUSIC_VIDEO_TYPE_ATV"
_UGC = "MUSIC_VIDEO_TYPE_UGC"
_ALBUM_REF = "ytmusic:MPREb_test"
_AUDIT_FILTER = "action LIKE 'catalog.search_result.%'"


class _FakeClock:
    """Reloj del drenador. Solo `sleep` lo mueve (y las pruebas, a mano)."""

    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc)
        self.sleeps: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)


class _FakeProvider:
    """`get_song_details` programable. `error` se lanza en cada llamada si está puesto."""

    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock
        self.error: Exception | None = None
        self.video_type: str | None = _ATV
        self.duration_s: int | None = 200
        self.detail_calls: list[str] = []
        self.call_times: list[datetime] = []

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.detail_calls.append(video_id)
        self.call_times.append(self._clock())
        if self.error is not None:
            raise self.error
        return SongDetails(
            video_id=video_id,
            title=f"Cancion {video_id}",
            author="Grupo Externo",
            duration_s=self.duration_s,
            video_type=self.video_type,
            playability_status="OK",
        )

    async def get_first_artist_credit(self, video_id: str):
        raise AssertionError("sin channel_id no debería pedirse el crédito del artista")


class _FakeResolution:
    """`ResolutionService.request` con el estado que se le programe."""

    def __init__(
        self,
        state: ResolutionState,
        resolution_id: uuid.UUID | None = None,
        *,
        rate_limited: bool = False,
    ) -> None:
        self._state = state
        self._resolution_id = resolution_id
        self._rate_limited = rate_limited
        self.requests: list[dict] = []

    async def request(self, *, track_id, user_id, session_id):
        self.requests.append({"track_id": track_id, "user_id": user_id, "session_id": session_id})
        return RequestedResolution(
            resolution_id=self._resolution_id,
            state=self._state,
            already_open=False,
            rate_limited=self._rate_limited,
        )


class _NoResolution:
    async def request(self, **kwargs):
        raise AssertionError("un item externo no pasa por la resolución")


class _World:
    def __init__(self, settings: Settings, *, cap: int) -> None:
        self.settings = settings
        self.cap = cap
        self.clock = _FakeClock()
        self.provider = _FakeProvider(self.clock)
        self._engines: list = []

    def _engine(self):
        engine = create_async_engine(self.settings.app_database_url, poolclass=NullPool)
        self._engines.append(engine)
        return engine

    def bulk_service(self) -> BulkDownloadService:
        engine = self._engine()
        return BulkDownloadService(
            engine=engine,
            acquisition=AcquisitionService(engine=engine, settings=AcquisitionSettings()),
            catalog=CatalogStore(engine),
            search_result_daily_cap=self.cap,
        )

    def drainer(self, *, resolution=None, batch: int = 10) -> BulkDrainer:
        engine = self._engine()
        return BulkDrainer(
            engine=engine,
            acquisition=AcquisitionService(engine=engine, settings=AcquisitionSettings()),
            permission_store=PermissionStore(engine),
            settings=BulkDrainSettings(batch=batch, provider_min_interval_seconds=6),
            clock=self.clock,
            resolution=resolution or _NoResolution(),  # type: ignore[arg-type]
            catalog_provider=lambda: self.provider,  # type: ignore[arg-type,return-value]
            search_result_daily_cap=self.cap,
            sleep=self.clock.sleep,
        )

    async def dispose(self) -> None:
        for engine in self._engines:
            await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_execute(test_db_env, _USER_PATTERN)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_execute(test_db_env, _USER_PATTERN)


@pytest.fixture
async def world(test_db_env: Settings):
    holder = _World(test_db_env, cap=3)
    yield holder
    await holder.dispose()


def _external(count: int) -> list[ExternalBulkTrack]:
    return [
        ExternalBulkTrack(video_id=f"vid{index:08d}", display_snapshot={"title": f"Pista {index}"})
        for index in range(count)
    ]


async def _create_external(
    world: _World, user: uuid.UUID, tracks: list[ExternalBulkTrack], *, acknowledge: bool = True
) -> uuid.UUID:
    created = await world.bulk_service().create_bulk(
        user_id=user,
        session_id=None,
        source_kind=BulkSourceKind.EXTERNAL_ALBUM,
        source_ref=_ALBUM_REF,
        external_tracks=tracks,
        acknowledge_deferral=acknowledge,
    )
    assert created.bulk is not None
    return created.bulk.id


async def _items(settings: Settings, bulk_id: uuid.UUID) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT position, track_id, state, deferred_reason, failure_class, attempts, "
        "next_attempt_at, job_id, resolution_id FROM bulk_download_item "
        "WHERE bulk_id = :b ORDER BY position",
        {"b": bulk_id},
    )


async def _count(settings: Settings, table: str) -> int:
    return int((await _owner_rows(settings, f"SELECT count(*) AS n FROM {table}"))[0]["n"])


async def _audit_rows(settings: Settings, user: uuid.UUID) -> list[dict]:
    return await _owner_rows(
        settings,
        f"SELECT action, occurred_at, actor_session_id FROM audit_event "
        f"WHERE actor_user_id = :u AND {_AUDIT_FILTER} ORDER BY occurred_at",
        {"u": user},
    )


async def _age_audit_rows(settings: Settings, user: uuid.UUID, *, hours: int) -> None:
    """`audit_event` es append-only (trigger 0007): el trigger se apaga solo el
    tiempo de este UPDATE de prueba y se vuelve a encender siempre.
    """
    guard = "ALTER TABLE audit_event {} TRIGGER audit_event_guard_update"
    await _owner_execute(settings, guard.format("DISABLE"))
    try:
        await _owner_execute(
            settings,
            f"UPDATE audit_event SET occurred_at = occurred_at - make_interval(hours => :h) "
            f"WHERE actor_user_id = :u AND {_AUDIT_FILTER}",
            {"u": user, "h": hours},
        )
    finally:
        await _owner_execute(settings, guard.format("ENABLE"))


# --- 1. D-219 de punta a punta -------------------------------------------------


async def test_d219_cap_tres_con_cinco_externas_se_materializan_tres_y_dos_esperan_al_tope(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "d219")
    tracks = _external(5)

    with pytest.raises(BulkDeferralNotAcknowledgedError) as refused:
        await _create_external(world, user, tracks, acknowledge=False)
    assert (refused.value.fits_today, refused.value.later) == (3, 2)
    assert await _count(test_db_env, "bulk_download_request") == 0
    assert await _count(test_db_env, "bulk_download_item") == 0

    bulk_id = await _create_external(world, user, tracks)
    drainer = world.drainer()

    first = await drainer.run_turn()

    assert first.admitted == 3 and first.still_deferred == 2
    items = await _items(test_db_env, bulk_id)
    assert [i["state"] for i in items] == ["active"] * 3 + ["deferred"] * 2, items
    assert all(i["track_id"] is not None for i in items[:3])
    assert all(i["deferred_reason"] == "daily_cap" and i["track_id"] is None for i in items[3:])
    assert world.provider.detail_calls == [t.video_id for t in tracks[:3]]
    assert await _count(test_db_env, "track") == 3
    assert await _count(test_db_env, "track_recording") == 3
    audit = await _audit_rows(test_db_env, user)
    assert len(audit) == 3  # el tope cuenta lo que materializó el drenador
    oldest = min(row["occurred_at"] for row in audit)
    assert all(i["next_attempt_at"] == oldest + timedelta(hours=24) for i in items[3:])

    # Mismo reloj: nada vence todavía, ningún turno gasta tope ni proveedor.
    again = await drainer.run_turn()
    assert again.admitted == 0
    assert len(world.provider.detail_calls) == 3

    await _age_audit_rows(test_db_env, user, hours=25)
    world.clock.now = items[3]["next_attempt_at"] + timedelta(seconds=1)

    last = await drainer.run_turn()

    assert last.admitted == 2
    items = await _items(test_db_env, bulk_id)
    assert [i["state"] for i in items] == ["active"] * 5, items
    assert world.provider.detail_calls == [t.video_id for t in tracks]
    assert await _count(test_db_env, "track") == 5


# --- 2. Sesión nula -------------------------------------------------------------


async def test_lote_sin_sesion_materializa_y_la_auditoria_lleva_sesion_nula(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "nullsess")
    bulk_id = await _create_external(world, user, _external(1))
    assert (
        await _owner_rows(
            test_db_env,
            "SELECT created_session_id FROM bulk_download_request WHERE id = :b",
            {"b": bulk_id},
        )
    )[0]["created_session_id"] is None

    result = await world.drainer().run_turn()

    assert result.admitted == 1 and result.errors == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert item["state"] == "active" and item["track_id"] is not None
    audit = await _audit_rows(test_db_env, user)
    assert [row["action"] for row in audit] == ["catalog.search_result.confirmed"]
    assert audit[0]["actor_session_id"] is None


# --- 3. Mapeada mientras tanto ----------------------------------------------------


async def test_externa_que_se_mapea_mientras_espera_se_asigna_sin_proveedor_ni_auditoria(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "mapped")
    (track,) = await _insert_tracks(test_db_env, 1)
    video_id = f"video-{track}"  # identidad ya confirmada, pero sin audio: no es visible aún
    bulk_id = await _create_external(
        world, user, [ExternalBulkTrack(video_id=video_id, display_snapshot={"title": "X"})]
    )
    assert (await _items(test_db_env, bulk_id))[0]["track_id"] is None

    asset_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, "
        "codec, bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, "
        "source_ref, acquired_at, acquired_by_source_id, state) "
        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
        "'youtube_music', 'x', now(), NULL, 'available')",
        {"id": asset_id, "sha": uuid.uuid4().hex},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, true, 'auto', now())",
        {"t": track, "a": asset_id},
    )

    result = await world.drainer().run_turn()

    assert result.errors == 0 and result.fulfilled == 1
    (item,) = await _items(test_db_env, bulk_id)
    assert item["track_id"] == track  # con audio ya en la pool: cumplido, sin job
    assert item["state"] == "fulfilled"
    assert world.provider.detail_calls == []
    assert await _audit_rows(test_db_env, user) == []
    assert await _count(test_db_env, "track") == 1


# --- 4. D-153 ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("video_type", "duration_s"), [(_UGC, 200), (_ATV, None)], ids=["no_oficial", "sin_duracion"]
)
async def test_d153_video_rechazado_falla_materialization_rejected_sin_escribir_catalogo(
    test_db_env: Settings, world: _World, video_type: str, duration_s: int | None
) -> None:
    world.provider.video_type = video_type
    world.provider.duration_s = duration_s
    user = await _insert_user(test_db_env, "d153")
    bulk_id = await _create_external(world, user, _external(1))

    result = await world.drainer().run_turn()

    assert result.failed == 1 and result.admitted == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "materialization_rejected")
    assert len(world.provider.detail_calls) == 1
    assert await _count(test_db_env, "track") == 0
    assert await _count(test_db_env, "track_recording") == 0
    assert await _audit_rows(test_db_env, user) == []


# --- 5. RateLimited ---------------------------------------------------------------


async def test_rate_limited_corta_la_fase_de_proveedor_y_el_siguiente_turno_sigue(
    test_db_env: Settings, world: _World
) -> None:
    world.provider.error = RateLimited("429")
    user = await _insert_user(test_db_env, "rl")
    bulk_id = await _create_external(world, user, _external(2))
    before = await _items(test_db_env, bulk_id)
    drainer = world.drainer()

    halted = await drainer.run_turn()

    assert halted.provider_halted is True
    assert halted.admitted == 0 and halted.failed == 0 and halted.retry_scheduled == 0
    assert len(world.provider.detail_calls) == 1  # el segundo item no llegó al proveedor
    assert await _items(test_db_env, bulk_id) == before
    assert all(i["attempts"] == 0 and i["next_attempt_at"] is None for i in before)

    world.provider.error = None
    # El freno de 60 s sobrevive al turno (R1b-M3): hasta que vence no se llama.
    still_halted = await drainer.run_turn()
    assert still_halted.provider_halted is True
    assert len(world.provider.detail_calls) == 1
    world.clock.now += timedelta(seconds=61)

    proceeded = await drainer.run_turn()

    assert proceeded.provider_halted is False
    assert proceeded.admitted == 2
    assert [i["state"] for i in await _items(test_db_env, bulk_id)] == ["active", "active"]


async def test_429_en_la_identidad_frena_sin_contar_intento_y_el_siguiente_turno_sigue(
    test_db_env: Settings, world: _World
) -> None:
    """R1'a-N1: el 429 llega como `TRANSIENT_FAILURE` con `rate_limited`."""
    user = await _insert_user(test_db_env, "id429")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, _ = await _insert_identity_item(test_db_env, user, track)
    limited = _FakeResolution(ResolutionState.TRANSIENT_FAILURE, rate_limited=True)
    drainer = world.drainer(resolution=limited)
    before = await _items(test_db_env, bulk_id)

    halted = await drainer.run_turn()

    assert halted.provider_halted is True
    assert halted.retry_scheduled == 0 and halted.failed == 0
    assert await _items(test_db_env, bulk_id) == before
    assert before[0]["attempts"] == 0 and before[0]["next_attempt_at"] is None

    await drainer.run_turn()  # frenado: no vuelve a llamar
    assert len(limited.requests) == 1


# --- 6. Errores transitorios -------------------------------------------------------


async def test_cinco_upstream_unavailable_seguidos_agotan_con_backoff_60_120_240_480(
    test_db_env: Settings, world: _World
) -> None:
    world.provider.error = UpstreamUnavailable("caído")
    user = await _insert_user(test_db_env, "transient")
    bulk_id = await _create_external(world, user, _external(1))
    drainer = world.drainer()

    for attempt, backoff in enumerate((60, 120, 240, 480), start=1):
        turn = await drainer.run_turn()
        assert turn.retry_scheduled == 1 and turn.failed == 0, attempt
        (item,) = await _items(test_db_env, bulk_id)
        assert item["state"] == "deferred", item
        assert item["attempts"] == attempt
        assert item["next_attempt_at"] == world.clock.now + timedelta(seconds=backoff)
        world.clock.now = item["next_attempt_at"]

    last = await drainer.run_turn()

    assert last.failed == 1 and last.retry_scheduled == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "provider_exhausted")
    assert len(world.provider.detail_calls) == 5
    assert await _count(test_db_env, "track") == 0


# --- 7. Identidad -------------------------------------------------------------------


async def _insert_identity_item(
    settings: Settings, user: uuid.UUID, track: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    """Lote activo con un item `deferred(identity)` sobre una pista sin identidad."""
    await _owner_execute(settings, "DELETE FROM track_recording WHERE track_id = :t", {"t": track})
    bulk_id, item_id = uuid.uuid4(), uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, 'liked', 'liked', 'active', 1)",
        {"id": bulk_id, "u": user},
    )
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item "
        "(id, bulk_id, position, track_id, variant_key, state, deferred_reason) "
        "VALUES (:id, :b, 0, :t, 'v0', 'deferred', 'identity')",
        {"id": item_id, "b": bulk_id, "t": track},
    )
    return bulk_id, item_id


async def test_identidad_needs_choice_deja_el_item_en_needs_pick_con_su_expediente(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "idchoice")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, _ = await _insert_identity_item(test_db_env, user, track)
    resolution_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO match_resolution "
        "(id, target_title, target_artists, request_kind, requested_by_user_id, state, track_id) "
        "VALUES (:id, 'T', '[]'::jsonb, 'import', :u, 'needs_choice', :t)",
        {"id": resolution_id, "u": user, "t": track},
    )
    resolution = _FakeResolution(ResolutionState.NEEDS_CHOICE, resolution_id)

    result = await world.drainer(resolution=resolution).run_turn()

    assert result.needs_pick == 1 and result.admitted == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert item["state"] == "needs_pick" and item["resolution_id"] == resolution_id
    assert [r["track_id"] for r in resolution.requests] == [track]
    assert resolution.requests[0]["session_id"] is None


async def test_identidad_no_candidates_falla_no_match(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "idnone")
    (track,) = await _insert_tracks(test_db_env, 1)
    bulk_id, _ = await _insert_identity_item(test_db_env, user, track)

    result = await world.drainer(
        resolution=_FakeResolution(ResolutionState.NO_CANDIDATES)
    ).run_turn()

    assert result.failed == 1 and result.admitted == 0
    (item,) = await _items(test_db_env, bulk_id)
    assert (item["state"], item["failure_class"]) == ("failed", "no_match")


# --- 8. Ritmo -------------------------------------------------------------------------


async def test_dos_materializaciones_en_un_turno_respetan_seis_segundos_entre_llamadas(
    test_db_env: Settings, world: _World
) -> None:
    user = await _insert_user(test_db_env, "pace")
    await _create_external(world, user, _external(2))

    result = await world.drainer().run_turn()

    assert result.admitted == 2
    times = world.provider.call_times
    assert len(times) == 2
    assert (times[1] - times[0]).total_seconds() >= 6
    assert world.clock.sleeps and all(s > 0 for s in world.clock.sleeps)
    assert sum(world.clock.sleeps) >= 6


# --- 9. El tope se repite dentro de la transacción del item ---------------------------


async def test_un_clic_concurrente_gasta_el_ultimo_hueco_y_el_item_se_aplaza_sin_materializar(
    test_db_env: Settings,
) -> None:
    """La lectura previa del tope pasa (0 de 1) y, mientras el drenador espera al
    proveedor, otro clic del mismo usuario se lleva el hueco. La comprobación
    dentro de la transacción del item es la que lo impide.
    """
    holder = _World(test_db_env, cap=1)
    try:
        user = await _insert_user(test_db_env, "race")
        bulk_id = await _create_external(holder, user, _external(1))
        other_click = plan_materialization(
            SongDetails(
                video_id="otroclic001",
                title="Otro",
                author="Grupo Externo",
                duration_s=100,
                video_type=_ATV,
                playability_status="OK",
            )
        )
        original = holder.provider.get_song_details

        async def details_then_concurrent_click(video_id: str) -> SongDetails:
            details = await original(video_id)
            engine = holder._engine()
            async with engine.begin() as connection:
                await materialize_planned_on(
                    connection, other_click, user_id=user, session_id=None, cap=10
                )
            return details

        holder.provider.get_song_details = details_then_concurrent_click  # type: ignore[method-assign]

        result = await holder.drainer().run_turn()

        assert result.admitted == 0 and result.still_deferred == 1
        (item,) = await _items(test_db_env, bulk_id)
        assert (item["state"], item["deferred_reason"]) == ("deferred", "daily_cap")
        assert item["track_id"] is None
        assert await _count(test_db_env, "track") == 1  # solo la del otro clic
        assert len(await _audit_rows(test_db_env, user)) == 1
    finally:
        await holder.dispose()
