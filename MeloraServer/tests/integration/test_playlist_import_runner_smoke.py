"""Humo de M20 S5a contra PostgreSQL real: `resolve_queued` y el SQL del runner.

El proveedor de YouTube Music no interviene: `rank_candidates` y la materialización se
sustituyen por dobles en `melora.matching.service`. Lo que se mide aquí es lo que escribe el SQL.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.library import playlist_import_store as import_store
from melora.library.playlist_import_service import PlaylistImportService
from melora.matching import service as service_module
from melora.matching.models import (
    Band,
    Resolution,
    ResolutionState,
    ScoreBreakdown,
    ScoredCandidate,
    Stage,
)
from melora.matching.resolver import Ranking
from melora.matching.service import ResolutionService
from melora.matching.settings import MatchingSettings
from melora.catalog.search_result_materialization import MaterializationResult
from melora.platform.config import Settings
from melora.providers.catalog import ArtistRef, CandidateTrack
from tests.integration.test_history_routes import World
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

NOW = datetime.now(UTC)


def _candidate(video_id: str) -> ScoredCandidate:
    return ScoredCandidate(
        candidate=CandidateTrack(video_id=video_id, title="T", artists=(ArtistRef("A"),)),
        breakdown=ScoreBreakdown(title_core=90),
        band=Band.HIGH,
        stage=Stage.SEARCH,
        rank=0,
    )


class _SongProvider:
    async def get_song_details(self, video_id: str) -> object:
        return object()


@pytest.fixture(autouse=True)
async def _clean_resolutions(world: World):
    yield
    async with world.engine.begin() as connection:
        refs = "(SELECT id FROM match_resolution WHERE source_reference LIKE 'spotify:track:s5a%')"
        await connection.execute(text(f"DELETE FROM playlist_item WHERE resolution_id IN {refs}"))
        await connection.execute(text(f"DELETE FROM match_candidate WHERE resolution_id IN {refs}"))
        await connection.execute(text("DELETE FROM match_resolution WHERE source_reference LIKE 'spotify:track:s5a%'"))


@pytest.fixture
def patched_search(monkeypatch: pytest.MonkeyPatch):
    """Devuelve el `track_id` que la «materialización» entregará y el resultado del buscador."""
    box: dict[str, object] = {"outcome": None, "track_id": None}

    async def fake_rank(target, provider, settings):
        return box["outcome"]

    async def fake_plan(*args, **kwargs):
        return object()

    async def fake_materialize(connection, plan, **kwargs):
        return MaterializationResult(track_id=box["track_id"], kind="reused")

    monkeypatch.setattr(service_module, "rank_candidates", fake_rank)
    monkeypatch.setattr(service_module, "plan_materialization", lambda details: None)
    monkeypatch.setattr(service_module, "prepare_materialization_plan", fake_plan)
    monkeypatch.setattr(service_module, "materialize_planned_on", fake_materialize)
    return box


async def _imported(test_db_env: Settings, world: World, source_ids: list[str]):
    """Una importación leída con una fila por `source_id`; devuelve (engine, user, import, playlist)."""
    user = await _user(test_db_env, world)
    playlist_id = _spotify_id()
    result = _result(playlist_id, tuple(_track(n, source) for n, source in enumerate(source_ids)))
    engine = create_app_engine(test_db_env)
    imports = PlaylistImportService(engine, _Provider(result))
    record = await imports.start(
        user, _url(playlist_id), download=False, allow_duplicate=False, can_download=False
    )
    assert await imports.run_reading(record.id) == "resolving"
    shown = await imports.get(user, record.id)
    assert shown is not None and shown.playlist_id is not None
    return engine, user, record.id, shown.playlist_id


def _resolver(engine) -> ResolutionService:
    return ResolutionService(
        engine=engine,
        provider_factory=lambda: _SongProvider(),  # type: ignore[arg-type, return-value]
        target_source=None,  # type: ignore[arg-type]
        settings=MatchingSettings(),
    )


async def _rows(world: World, sql: str, **params):
    async with world.engine.connect() as connection:
        return (await connection.execute(text(sql), params)).all()


async def _first_resolution(world: World, playlist_id: uuid.UUID) -> uuid.UUID:
    rows = await _rows(
        world,
        "SELECT resolution_id FROM playlist_item WHERE playlist_id = :p ORDER BY position LIMIT 1",
        p=playlist_id,
    )
    return rows[0].resolution_id


async def test_confianza_alta_rellena_la_fila_en_el_sitio_sin_subir_la_revision(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    track = await world.track()
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, user, _import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    before = (await _rows(world, "SELECT revision FROM playlist WHERE id = :p", p=playlist_id))[0].revision
    patched_search["outcome"] = Ranking(ranked=(_candidate("vid-" + source[:6]),), filtered=())
    patched_search["track_id"] = track

    outcome = await _resolver(engine).resolve_queued(resolution_id, cap=100)

    assert outcome.state is ResolutionState.RESOLVED_AUTO
    item = (await _rows(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist_id))[0]
    assert item.track_id == track
    after = (await _rows(world, "SELECT revision FROM playlist WHERE id = :p", p=playlist_id))[0].revision
    assert after == before, "resolver una fila no puede subir `playlist.revision` (ADR-0032 §2)"
    dossier = (
        await _rows(
            world,
            "SELECT state, track_id, chosen_video_id FROM match_resolution WHERE id = :r",
            r=resolution_id,
        )
    )[0]
    assert (dossier.state, dossier.track_id) == ("resolved_auto", track)
    assert dossier.chosen_video_id == "vid-" + source[:6]
    await engine.dispose()


async def test_sin_confianza_queda_needs_choice_y_la_fila_sigue_vacia(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, _user_id, _import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    patched_search["outcome"] = Resolution(
        state=ResolutionState.NEEDS_CHOICE, alternatives=(_candidate("dudoso"),)
    )

    outcome = await _resolver(engine).resolve_queued(resolution_id, cap=100)

    assert outcome.state is ResolutionState.NEEDS_CHOICE
    item = (await _rows(world, "SELECT track_id FROM playlist_item WHERE playlist_id = :p", p=playlist_id))[0]
    assert item.track_id is None
    candidates = await _rows(world, "SELECT video_id FROM match_candidate WHERE resolution_id = :r", r=resolution_id)
    assert [row.video_id for row in candidates] == ["dudoso"]
    await engine.dispose()


async def test_fallo_transitorio_se_reintenta_pasado_el_plazo_y_caduca_pasada_la_ventana(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, _user_id, _import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    patched_search["outcome"] = Resolution(
        state=ResolutionState.TRANSIENT_FAILURE, failure_kind="RateLimited"
    )

    outcome = await _resolver(engine).resolve_queued(resolution_id, cap=100)

    assert outcome.state is ResolutionState.TRANSIENT_FAILURE and outcome.rate_limited
    # El reloj de ahora, no `NOW`: en la batería completa este módulo se importa mucho más de 10 min antes de
    # ejecutarse y la ventana `NOW + 10 min` ya quedaría por detrás del fallo recién escrito (falló así dos baterías).
    now = datetime.now(UTC)
    async with engine.connect() as connection:
        recent = await import_store.list_due_resolutions(
            connection, retry_before=now - timedelta(minutes=10), per_user_limit=10
        )
        later = await import_store.list_due_resolutions(
            connection, retry_before=now + timedelta(minutes=10), per_user_limit=10
        )
    assert resolution_id not in [due.resolution_id for due in recent]
    assert resolution_id in [due.resolution_id for due in later]
    async with engine.begin() as connection:
        assert await import_store.expire_stale_transient(connection, now + timedelta(hours=1)) >= 1
    state = (await _rows(world, "SELECT state, failure_kind FROM match_resolution WHERE id = :r", r=resolution_id))[0]
    assert (state.state, state.failure_kind) == ("expired", None)
    await engine.dispose()


async def test_reutiliza_el_mapeo_que_otro_resolvio_mientras_tanto(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    track = await world.track()
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, user, _import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    other_user = await _user(test_db_env, world)
    mapped_id = uuid.uuid4()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO match_resolution (id, track_id, target_title, target_artists, "
                "source_reference, request_kind, requested_by_user_id, state) "
                "VALUES (:id, :t, 'x', '[]'::jsonb, :ref, 'import', :u, 'resolved_auto')"
            ),
            {"id": mapped_id, "t": track, "ref": f"spotify:track:{source}", "u": other_user},
        )
    patched_search["outcome"] = AssertionError("no debe buscar en YouTube Music")

    outcome = await _resolver(engine).resolve_queued(resolution_id, cap=100)

    assert outcome.reused
    item = (await _rows(world, "SELECT track_id, resolution_id FROM playlist_item WHERE playlist_id = :p", p=playlist_id))[0]
    assert (item.track_id, item.resolution_id) == (track, mapped_id)
    old = (await _rows(world, "SELECT state FROM match_resolution WHERE id = :r", r=resolution_id))[0]
    assert old.state == "expired"
    await engine.dispose()


async def test_cierra_la_importacion_sin_pendientes_interrumpe_readings_viejas_y_purga(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    track = await world.track()
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, user, import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    async with engine.begin() as connection:
        assert await import_store.finish_idle_imports(connection) == 0
    still = (await _rows(world, "SELECT state FROM playlist_import WHERE id = :i", i=import_id))[0]
    assert still.state == "resolving", "con una fila `queued` no se cierra"

    patched_search["outcome"] = Ranking(ranked=(_candidate("v" + source[:6]),), filtered=())
    patched_search["track_id"] = track
    await _resolver(engine).resolve_queued(resolution_id, cap=100)
    async with engine.begin() as connection:
        await import_store.finish_idle_imports(connection)
    done = (await _rows(world, "SELECT state, finished_at FROM playlist_import WHERE id = :i", i=import_id))[0]
    assert done.state == "finished" and done.finished_at is not None

    old_reading = uuid.uuid4()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO playlist_import (id, user_id, origin_provider, origin_external_id, state, "
                "download_requested) "
                "VALUES (:id, :u, 'spotify', :e, 'reading', false)"
            ),
            {"id": old_reading, "u": user, "e": _spotify_id()},
        )
    async with engine.begin() as connection:
        # El reloj de ahora, no `NOW`: en la batería completa este módulo se importa minutos antes de
        # ejecutarse y `created_at` (el `now()` de la base) ya quedaría por delante del corte.
        interrupted = await import_store.interrupt_stale_readings(
            connection, datetime.now(UTC) + timedelta(minutes=1)
        )
    assert interrupted >= 1
    failed = (await _rows(world, "SELECT state, failure_class FROM playlist_import WHERE id = :i", i=old_reading))[0]
    assert (failed.state, failed.failure_class) == ("failed", "interrupted")

    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE playlist_import SET finished_at = now() - interval '31 days' WHERE id = :i"),
            {"i": import_id},
        )
    async with engine.begin() as connection:
        await import_store.purge_old_imports(connection, NOW - timedelta(days=30))
    assert not await _rows(world, "SELECT 1 FROM playlist_import WHERE id = :i", i=import_id)
    assert await _rows(world, "SELECT 1 FROM playlist WHERE id = :p", p=playlist_id), "la playlist no se toca"
    assert await _rows(world, "SELECT 1 FROM playlist_import WHERE id = :i", i=old_reading), "ni los trabajos recientes"
    await engine.dispose()
