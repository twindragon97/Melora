"""Humo contra PostgreSQL real: elección manual sin pista y lote de descarga perezoso.

Como en `test_playlist_import_runner_smoke`, el proveedor de YouTube Music y la materialización se sustituyen por dobles en
`melora.matching.service`; lo que se mide es lo que escribe el SQL y la transacción.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog.search_result_materialization import MaterializationResult
from melora.data.engine import create_app_engine
from melora.library.playlist_import_service import PlaylistImportService
from melora.matching import service as service_module
from melora.matching.models import Band, Resolution, ResolutionState
from melora.matching.resolver import Ranking
from melora.matching.service import ChoiceOutcome, ResolutionNotFoundError, ResolutionService
from melora.matching.settings import MatchingSettings
from melora.platform.config import Settings
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_runner_smoke import (
    _candidate,
    _rows,
    _SongProvider,
)
from tests.integration.test_spotify_import_creation_smoke import (  # noqa: F401  (fixtures)
    _migrated,
    _Provider,
    _result,
    _spotify_id,
    _track,
    _url,
    _user,
    world,
)

_PREFIX = "s5b"


@pytest.fixture(autouse=True)
async def _clean(world: World):
    yield
    async with world.engine.begin() as connection:
        params = {"u": world.user_ids}
        refs = f"(SELECT id FROM match_resolution WHERE source_reference LIKE 'spotify:track:{_PREFIX}%')"
        for sql in (
            "DELETE FROM bulk_download_item WHERE bulk_id IN "
            "(SELECT id FROM bulk_download_request WHERE user_id = ANY(:u))",
            "DELETE FROM bulk_download_request WHERE user_id = ANY(:u)",
            f"DELETE FROM playlist_item WHERE resolution_id IN {refs}",
            f"DELETE FROM match_candidate WHERE resolution_id IN {refs}",
            f"DELETE FROM match_resolution WHERE source_reference LIKE 'spotify:track:{_PREFIX}%'",
        ):
            await connection.execute(text(sql), params if ":u" in sql else {})


class _Doubles:
    def __init__(self) -> None:
        self.outcome: object = None
        self.track_id: uuid.UUID | None = None
        self.daily_cap_reached = False


@pytest.fixture
def doubles(monkeypatch: pytest.MonkeyPatch) -> _Doubles:
    box = _Doubles()

    async def fake_rank(target, provider, settings):
        return box.outcome

    async def fake_plan(*args, **kwargs):
        return object()

    async def fake_materialize(connection, plan, **kwargs):
        if box.daily_cap_reached:
            raise SearchResultDailyCapReachedError(limit=1)
        return MaterializationResult(track_id=box.track_id, kind="reused")

    monkeypatch.setattr(service_module, "rank_candidates", fake_rank)
    monkeypatch.setattr(service_module, "plan_materialization", lambda details: None)
    monkeypatch.setattr(service_module, "prepare_materialization_plan", fake_plan)
    monkeypatch.setattr(service_module, "materialize_planned_on", fake_materialize)
    return box


def _source() -> str:
    return _PREFIX + uuid.uuid4().hex[:19]


async def _import(
    engine, user: uuid.UUID, sources: list[str], *, download: bool
) -> tuple[uuid.UUID, uuid.UUID]:
    """Una importación leída con una fila por fuente; devuelve (import_id, playlist_id)."""
    playlist_id = _spotify_id()
    result = _result(playlist_id, tuple(_track(n, source) for n, source in enumerate(sources)))
    imports = PlaylistImportService(engine, _Provider(result))
    record = await imports.start(
        user, _url(playlist_id), download=download, allow_duplicate=False, can_download=download
    )
    assert await imports.run_reading(record.id) == "resolving"
    shown = await imports.get(user, record.id)
    assert shown is not None and shown.playlist_id is not None
    return record.id, shown.playlist_id


def _service(engine, *, cap: int | None = 100) -> ResolutionService:
    return ResolutionService(
        engine=engine,
        provider_factory=lambda: _SongProvider(),  # type: ignore[arg-type, return-value]
        target_source=None,  # type: ignore[arg-type]
        settings=MatchingSettings(),
        acquisition=AcquisitionService(engine=engine, settings=AcquisitionSettings()),
        search_result_daily_cap=cap,
    )


async def _resolution_of(world: World, playlist_id: uuid.UUID, position: int = 0) -> uuid.UUID:
    rows = await _rows(
        world,
        "SELECT resolution_id FROM playlist_item WHERE playlist_id = :p ORDER BY position LIMIT 1 OFFSET :o",
        p=playlist_id,
        o=position,
    )
    return rows[0].resolution_id


async def _open_pick(service: ResolutionService, doubles: _Doubles, resolution_id: uuid.UUID, video_id: str):
    doubles.outcome = Resolution(state=ResolutionState.NEEDS_CHOICE, alternatives=(_candidate(video_id),))
    outcome = await service.resolve_queued(resolution_id, cap=100)
    assert outcome.state is ResolutionState.NEEDS_CHOICE


async def _downloadable_track(world: World) -> uuid.UUID:
    track = await world.track()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                "VALUES (:id, :t, :v, 'matched_manual')"
            ),
            {"id": uuid.uuid4(), "t": track, "v": "vid" + uuid.uuid4().hex[:8]},
        )
    return track


async def test_elegir_rellena_todas_las_filas_del_expediente_sin_subir_la_revision(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    source = _source()
    _import_a, playlist_a = await _import(engine, user, [source], download=False)
    _import_b, playlist_b = await _import(engine, user, [source], download=False)
    resolution_id = await _resolution_of(world, playlist_a)
    assert await _resolution_of(world, playlist_b) == resolution_id, "una pregunta abierta por canción y usuario"
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    before = {
        playlist: (await _rows(world, "SELECT revision FROM playlist WHERE id = :p", p=playlist))[0].revision
        for playlist in (playlist_a, playlist_b)
    }
    track = await world.track()
    doubles.track_id = track

    outcome = await service.choose(resolution_id=resolution_id, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    assert outcome is ChoiceOutcome.CONFIRMED
    for playlist in (playlist_a, playlist_b):
        item = (await _rows(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist))[0]
        assert item.track_id == track
        after = (await _rows(world, "SELECT revision FROM playlist WHERE id = :p", p=playlist))[0].revision
        assert after == before[playlist], "rellenar una casilla no sube `playlist.revision` (ADR-0032 §2)"
    dossier = (
        await _rows(
            world,
            "SELECT state, track_id, chosen_video_id FROM match_resolution WHERE id = :r",
            r=resolution_id,
        )
    )[0]
    assert (dossier.state, dossier.track_id, dossier.chosen_video_id) == ("resolved_manual", track, "elegido")
    await engine.dispose()


async def test_el_expediente_abierto_de_otro_usuario_es_un_404_y_no_toca_nada(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    owner = await _user(test_db_env, world)
    stranger = await _user(test_db_env, world)
    _import_id, playlist = await _import(engine, owner, [_source()], download=False)
    resolution_id = await _resolution_of(world, playlist)
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    doubles.track_id = await world.track()

    with pytest.raises(ResolutionNotFoundError):
        await service.choose(resolution_id=resolution_id, user_id=stranger, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    item = (await _rows(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist))[0]
    assert item.track_id is None
    state = (await _rows(world, "SELECT state FROM match_resolution WHERE id = :r", r=resolution_id))[0].state
    assert state == "needs_choice"
    await engine.dispose()


async def test_tope_diario_agotado_al_elegir_lo_deshace_todo(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    _import_id, playlist = await _import(engine, user, [_source()], download=False)
    resolution_id = await _resolution_of(world, playlist)
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    doubles.daily_cap_reached = True

    with pytest.raises(SearchResultDailyCapReachedError):
        await service.choose(resolution_id=resolution_id, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    item = (await _rows(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist))[0]
    assert item.track_id is None
    state = (await _rows(world, "SELECT state FROM match_resolution WHERE id = :r", r=resolution_id))[0].state
    assert state == "needs_choice", "sigue siendo una pregunta abierta"
    await engine.dispose()


async def test_el_lote_nace_con_la_primera_fila_resuelta_y_crece_con_la_elegida(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    import_id, playlist = await _import(engine, user, [_source(), _source()], download=True)
    first = await _resolution_of(world, playlist, 0)
    second = await _resolution_of(world, playlist, 1)
    service = _service(engine)
    assert not await _rows(world, "SELECT 1 FROM bulk_download_request WHERE user_id = :u", u=user)
    await _open_pick(service, doubles, second, "elegido")

    doubles.outcome = Ranking(ranked=(_candidate("v-auto"),), filtered=())
    doubles.track_id = await _downloadable_track(world)
    await service.resolve_queued(first, cap=100)

    bulk = (
        await _rows(
            world,
            "SELECT id, source_kind, source_ref, item_count FROM bulk_download_request WHERE user_id = :u",
            u=user,
        )
    )
    assert [(b.source_kind, b.source_ref, b.item_count) for b in bulk] == [("playlist_import", str(import_id), 1)]
    linked = (await _rows(world, "SELECT bulk_id FROM playlist_import WHERE id = :i", i=import_id))[0].bulk_id
    assert linked == bulk[0].id

    doubles.track_id = await _downloadable_track(world)
    await service.choose(resolution_id=second, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    items = await _rows(world, "SELECT track_id, position FROM bulk_download_item WHERE bulk_id = :b", b=bulk[0].id)
    assert sorted(item.position for item in items) == [0, 1]
    count = (await _rows(world, "SELECT item_count FROM bulk_download_request WHERE id = :b", b=bulk[0].id))[0]
    assert count.item_count == 2
    await engine.dispose()


async def test_sin_descargar_marcado_no_hay_lote(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    _import_id, playlist = await _import(engine, user, [_source()], download=False)
    resolution_id = await _resolution_of(world, playlist)
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    doubles.track_id = await _downloadable_track(world)

    await service.choose(resolution_id=resolution_id, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    assert not await _rows(world, "SELECT 1 FROM bulk_download_request WHERE user_id = :u", u=user)
    assert not await _rows(world, "SELECT 1 FROM job_requester WHERE user_id = :u", u=user)
    await engine.dispose()


async def test_con_el_lote_terminado_la_descarga_es_individual(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    import_id, playlist = await _import(engine, user, [_source(), _source()], download=True)
    first = await _resolution_of(world, playlist, 0)
    second = await _resolution_of(world, playlist, 1)
    service = _service(engine)
    await _open_pick(service, doubles, second, "elegido")
    doubles.outcome = Ranking(ranked=(_candidate("v-auto"),), filtered=())
    doubles.track_id = await _downloadable_track(world)
    await service.resolve_queued(first, cap=100)
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE bulk_download_request SET state = 'finished', finished_at = now() WHERE user_id = :u"),
            {"u": user},
        )
    chosen_track = await _downloadable_track(world)
    doubles.track_id = chosen_track

    await service.choose(resolution_id=second, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]

    items = await _rows(world, "SELECT 1 FROM bulk_download_item i JOIN bulk_download_request b ON b.id = i.bulk_id WHERE b.user_id = :u", u=user)
    assert len(items) == 1, "el lote terminado no recibe la fila nueva"
    requesters = await _rows(
        world,
        "SELECT r.origin FROM job_requester r JOIN acquisition_job j ON j.id = r.job_id "
        "WHERE r.user_id = :u AND j.track_id = :t",
        u=user,
        t=chosen_track,
    )
    assert [row.origin for row in requesters] == ["playlist_import"]
    await engine.dispose()


async def test_elegir_avisa_a_cada_importacion_del_usuario_con_filas_del_expediente(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    from tests.integration.test_playlist_import_realtime_smoke import _Inbox

    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    source = _source()
    import_a, playlist_a = await _import(engine, user, [source], download=False)
    import_b, _playlist_b = await _import(engine, user, [source], download=False)
    resolution_id = await _resolution_of(world, playlist_a)
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    doubles.track_id = await world.track()
    inbox = _Inbox()
    await inbox.open(test_db_env)
    try:
        await service.choose(resolution_id=resolution_id, user_id=user, video_id="elegido", session_id=None)  # type: ignore[arg-type]
        await inbox.settle()
        assert set(inbox.pairs) == {(user, import_a), (user, import_b)}
    finally:
        await inbox.close()
        await engine.dispose()


async def test_descartar_un_pick_de_importacion_avisa_y_la_fila_queda_sin_resolver(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    from tests.integration.test_playlist_import_realtime_smoke import _Inbox

    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    import_id, playlist = await _import(engine, user, [_source()], download=False)
    resolution_id = await _resolution_of(world, playlist)
    service = _service(engine)
    await _open_pick(service, doubles, resolution_id, "elegido")
    inbox = _Inbox()
    await inbox.open(test_db_env)
    try:
        outcome = await service.choose(resolution_id=resolution_id, user_id=user, video_id=None, session_id=None)  # type: ignore[arg-type]
        await inbox.settle()
        assert outcome is ChoiceOutcome.DISMISSED
        assert (user, import_id) in inbox.pairs
        state = (await _rows(world, "SELECT state FROM match_resolution WHERE id = :r", r=resolution_id))[0].state
        assert state == "dismissed"
    finally:
        await inbox.close()
        await engine.dispose()


async def test_el_tope_diario_al_resolver_deja_el_expediente_en_cola(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    _import_id, playlist = await _import(engine, user, [_source()], download=False)
    resolution_id = await _resolution_of(world, playlist)
    doubles.outcome = Ranking(ranked=(_candidate("v-auto"),), filtered=())
    doubles.daily_cap_reached = True

    outcome = await _service(engine).resolve_queued(resolution_id, cap=100)

    assert outcome.daily_cap is True
    state = (await _rows(world, "SELECT state FROM match_resolution WHERE id = :r", r=resolution_id))[0].state
    assert state == "queued"
    await engine.dispose()


async def test_un_expediente_caducado_no_se_adopta_y_no_es_la_respuesta_de_nadie(
    test_db_env: Settings, world: World, doubles: _Doubles
) -> None:
    from melora.matching import store as matching_store

    engine = create_app_engine(test_db_env)
    user = await _user(test_db_env, world)
    source = _source()
    _import_id, playlist = await _import(engine, user, [source], download=False)
    resolution_id = await _resolution_of(world, playlist)
    track = await world.track()
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'expired' WHERE id = :r"), {"r": resolution_id}
        )
    async with engine.begin() as connection:
        adopted = await matching_store.adopt_resolved_mapping(
            connection, resolution_id=resolution_id, mapped_resolution_id=resolution_id, track_id=track
        )
    assert adopted == -1, "un expediente que ya no está abierto no se adopta (S-N1)"

    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'dismissed', track_id = :t WHERE id = :r"),
            {"t": track, "r": resolution_id},
        )
    async with engine.connect() as connection:
        found = await matching_store.find_resolved_mapping(connection, f"spotify:track:{source}")
    assert found is None, "un expediente descartado nunca es la respuesta de todos (S-N3)"
    await engine.dispose()
