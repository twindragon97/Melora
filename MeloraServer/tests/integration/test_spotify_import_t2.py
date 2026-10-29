"""M20 T2 (spec `m20-spotify-import.md` §5): el runner y la elección manual, por HTTP real.

Reanudar tras un reinicio, tope diario, lote perezoso y la elección que rellena todas las filas
del expediente. Mismas costuras que T1: Spotify y la búsqueda son dobles; el runner se acciona
con `run_turn`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from melora.matching.models import Band, Resolution, ResolutionState  # noqa: F401
from melora.matching.resolver import Ranking
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_choice_smoke import (  # noqa: F401
    _Doubles,
    _downloadable_track,
    doubles,
)
from tests.integration.test_playlist_import_runner_smoke import _candidate, _rows
from tests.integration.test_spotify_import_creation_smoke import _spotify_id
from tests.integration.test_spotify_import_t1 import (  # noqa: F401  (fixtures)
    IMPORTS,
    _migrated,
    make_stack,
    open_pick_outcome,
    provider_for,
    resolutions_by_position,
    source,
    world,
)


def auto_outcome(video_id: str = "autoAAAAAAA") -> Ranking:
    return Ranking(ranked=(_candidate(video_id),), filtered=())


# --- reinicio --------------------------------------------------------------------------------


async def test_un_arranque_nuevo_interrumpe_las_readings_y_reanuda_las_filas_queued(
    world: World, make_stack, doubles: _Doubles
) -> None:
    # Dos procesos "antes del reinicio": uno dejó una lectura a medias, otro filas `queued`.
    stuck_source, half_source = _spotify_id(), _spotify_id()
    song = source()
    stack = make_stack(provider_for(half_source, [song]))
    _owner, header, _ = await stack.login()
    _other, other_header, _ = await stack.login()
    primed = await stack.primed_runner()  # el arranque anterior ya hizo su purga
    queued = (await stack.post_import(header, half_source)).json()
    assert await stack.app.state.playlist_import_service.run_reading(queued["id"]) == "resolving"
    stuck = (await stack.post_import(other_header, stuck_source)).json()
    assert stuck["state"] == "reading"
    # Más vieja que el plazo de lectura más el margen: sólo así se da por muerta (una reciente
    # podría estar leyéndola otra réplica).
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE playlist_import SET created_at = now() - interval '1 hour' WHERE id = :id"),
            {"id": uuid.UUID(stuck["id"])},
        )
    playlist_id = (await stack.get_import(header, queued["id"])).json()["playlist_id"]
    assert (await stack.get_import(header, queued["id"])).json()["counts"]["pending"] == 1
    del primed

    doubles.outcome = auto_outcome()
    doubles.track_id = await world.track()
    restarted = stack.runner()  # proceso nuevo: aún no ha purgado readings
    turn = await restarted.run_turn()

    assert turn.interrupted >= 1
    killed = (await stack.get_import(other_header, stuck["id"])).json()
    assert (killed["state"], killed["failure_class"], killed["playlist_id"]) == ("failed", "interrupted", None)
    resumed = (await stack.get_import(header, queued["id"])).json()
    assert resumed["counts"]["matched"] == 1 and resumed["counts"]["pending"] == 0
    assert resumed["state"] == "finished", "sin pendientes la importación se cierra"
    detail = await stack.detail(header, playlist_id)
    assert [item["row"]["position"] for item in detail.json()["items"]] == [1]


# --- tope diario -----------------------------------------------------------------------------


async def test_tope_diario_agotado_pausa_al_usuario_y_se_reanuda_al_haber_hueco(
    world: World, make_stack, doubles: _Doubles
) -> None:
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [source()]))
    _owner, header, _ = await stack.login()
    capped = await stack.primed_runner(cap=0)
    created = (await stack.post_import(header, playlist_source)).json()
    doubles.outcome = auto_outcome()
    doubles.track_id = await world.track()

    turn = await capped.run_turn()

    assert turn.read == 1 and turn.paused_users >= 1 and turn.resolved == 0
    paused = (await stack.get_import(header, created["id"])).json()
    assert paused["counts"]["pending"] == 1 and paused["state"] == "resolving"
    assert paused["paused_until"] is not None, "el cliente puede decir «reanuda a las…»"

    roomy = stack.runner(cap=100)
    turn = await roomy.run_turn()

    assert turn.resolved == 1
    resumed = (await stack.get_import(header, created["id"])).json()
    assert resumed["counts"]["pending"] == 0 and resumed["counts"]["matched"] == 1
    assert resumed["paused_until"] is None


# --- elección manual -------------------------------------------------------------------------


async def test_elegir_rellena_todas_las_filas_del_expediente_en_todas_las_importaciones(
    world: World, make_stack, doubles: _Doubles
) -> None:
    song = source()
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [song]))
    _owner, header, _ = await stack.login()
    doubles.outcome = open_pick_outcome()
    runner = await stack.primed_runner()
    playlists = []
    for _ in range(2):
        created = (await stack.post_import(header, playlist_source, duplicate=True)).json()
        await runner.run_turn()
        playlists.append((await stack.get_import(header, created["id"])).json()["playlist_id"])
    (resolution,) = set(await resolutions_by_position(world, playlists[0])) | set(
        await resolutions_by_position(world, playlists[1])
    )
    before = [(await stack.detail(header, p)).json()["playlist"]["revision"] for p in playlists]
    track = await world.track()
    doubles.track_id = track

    chosen = await stack.choose(header, resolution)

    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["state"] == "resolved_manual"
    for playlist_id, revision in zip(playlists, before, strict=True):
        body = (await stack.detail(header, playlist_id)).json()
        assert [item["row"]["track"]["id"] for item in body["items"]] == [str(track)]
        assert body["unresolved_items"] == []
        assert body["playlist"]["revision"] == revision
    dossier = (await _rows(world, "SELECT state, track_id FROM match_resolution WHERE id = :r", r=resolution))[0]
    assert (dossier.state, dossier.track_id) == ("resolved_manual", track)


async def test_lote_perezoso_nace_con_la_primera_fila_resuelta_y_la_elegida_entra_en_el_lote(
    world: World, make_stack, doubles: _Doubles
) -> None:
    first_source, second_source = source(), source()
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [first_source, second_source]))
    _owner, header, _ = await stack.login()
    runner = await stack.primed_runner()
    created = (await stack.post_import(header, playlist_source, download=True)).json()
    assert created["download_requested"] is True
    imports = stack.app.state.playlist_import_service
    assert await imports.run_reading(created["id"]) == "resolving"
    shown = (await stack.get_import(header, created["id"])).json()
    assert shown["bulk_id"] is None, "con todo pendiente aún no hay lote"
    playlist_id = shown["playlist_id"]
    first, second = await resolutions_by_position(world, playlist_id)
    # La segunda fila queda como pregunta abierta; la primera la resuelve el runner.
    doubles.outcome = open_pick_outcome()
    assert (await stack.app.state.resolution_service.resolve_queued(second, cap=100)).state is (
        ResolutionState.NEEDS_CHOICE
    )
    doubles.outcome = auto_outcome()
    doubles.track_id = await _downloadable_track(world)

    turn = await runner.run_turn()

    assert turn.resolved == 1
    nascido = (await stack.get_import(header, created["id"])).json()
    assert nascido["bulk_id"] is not None
    bulk = (await _rows(world, "SELECT item_count, source_kind FROM bulk_download_request WHERE id = :b", b=nascido["bulk_id"]))[0]
    assert (bulk.item_count, bulk.source_kind) == (1, "playlist_import")
    assert nascido["counts"]["needs_pick"] == 1 and nascido["state"] == "finished"

    doubles.track_id = await _downloadable_track(world)
    chosen = await stack.choose(header, second)

    assert chosen.status_code == 200, chosen.text
    items = await _rows(
        world, "SELECT position FROM bulk_download_item WHERE bulk_id = :b ORDER BY position", b=nascido["bulk_id"]
    )
    assert [item.position for item in items] == [0, 1]
    grown = (await _rows(world, "SELECT item_count FROM bulk_download_request WHERE id = :b", b=nascido["bulk_id"]))[0]
    assert grown.item_count == 2
    del first


# --- cifras con datos reales -----------------------------------------------------------------


async def test_cifras_downloaded_download_failed_y_already_on_server(
    world: World, make_stack, doubles: _Doubles
) -> None:
    sources = [source(), source(), source()]
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, sources))
    _owner, header, _ = await stack.login()
    runner = await stack.primed_runner()
    created = (await stack.post_import(header, playlist_source, download=True)).json()
    await stack.app.state.playlist_import_service.run_reading(created["id"])
    playlist_id = (await stack.get_import(header, created["id"])).json()["playlist_id"]
    rows = await resolutions_by_position(world, playlist_id)
    # Cada fila se resuelve a su propia pista descargable; la primera abre el lote.
    doubles.outcome = auto_outcome()
    for resolution in rows:
        doubles.track_id = await _downloadable_track(world)
        await stack.app.state.resolution_service.resolve_queued(resolution, cap=100)
    shown = (await stack.get_import(header, created["id"])).json()
    bulk_id = shown["bulk_id"]
    assert bulk_id is not None and shown["counts"]["matched"] == 3
    assert shown["counts"]["downloaded"] == 0 and shown["counts"]["download_failed"] == 0

    async with world.engine.begin() as connection:
        for position, state in ((0, "fulfilled"), (1, "failed")):
            await connection.execute(
                text("UPDATE bulk_download_item SET state = :s WHERE bulk_id = :b AND position = :p"),
                {"s": state, "b": bulk_id, "p": position},
            )
    counts = (await stack.get_import(header, created["id"])).json()["counts"]
    assert (counts["downloaded"], counts["download_failed"], counts["already_on_server"]) == (1, 1, 0)

    # Sin descarga pedida, una pista que el servidor ya tiene cuenta como «ya en el servidor».
    other_source = source()
    stack2_provider = provider_for(_spotify_id(), [other_source])
    stack.app.state.playlist_import_service._provider = stack2_provider
    on_server = await world.track()
    async with world.engine.begin() as connection:
        asset = await insertar_asset(connection)
        await enlazar(connection, on_server, asset, is_primary=True, bound_at=datetime.now(UTC))
    second = (await stack.post_import(header, stack2_provider._result.source_id)).json()
    doubles.outcome = auto_outcome("otroAAAAAAA")
    doubles.track_id = on_server
    await runner.run_turn()
    final = (await stack.get_import(header, second["id"])).json()
    assert final["counts"]["matched"] == 1
    assert final["counts"]["already_on_server"] == 1 and final["bulk_id"] is None
    assert uuid.UUID(final["id"]) and IMPORTS
