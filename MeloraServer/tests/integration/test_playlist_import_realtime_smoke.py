"""Humo de M20 S6 contra PostgreSQL real: `NOTIFY melora_imports`, su relectura y los picks.

Lo que se mide es el SQL nuevo: qué avisos salen de cada transición, que la relectura exige el
par (dueño, importación) y que los picks de importación aparecen sólo al dueño, uno por
expediente y con el `display_snapshot` del expediente.
"""

from __future__ import annotations

import asyncio
import json
import uuid

from sqlalchemy import text

from melora.library import playlist_import_store as import_store
from melora.matching import store as matching_store
from melora.matching.models import Resolution, ResolutionState
from melora.platform.config import Settings
from melora.realtime.listener import connect_with_app_role, parse_import_payload
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_runner_smoke import (  # noqa: F401  (fixtures)
    _candidate,
    _clean_resolutions,
    _first_resolution,
    _imported,
    _resolver,
    _rows,
    patched_search,
)
from tests.integration.test_spotify_import_creation_smoke import (  # noqa: F401  (fixtures)
    _migrated,
    _user,
    world,
)


class _Inbox:
    """Una conexión que escucha `melora_imports` como lo hace el listener."""

    def __init__(self) -> None:
        self.pairs: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.raw: list[str] = []
        self._connection = None

    async def open(self, settings: Settings) -> None:
        self._connection = await connect_with_app_role(settings)
        await self._connection.add_listener("melora_imports", self._on_message)

    def _on_message(self, _connection, _pid, _channel, payload: str) -> None:
        self.raw.append(payload)
        pair = parse_import_payload(payload)
        assert pair is not None, "el aviso real no pasa el parseo estricto del listener"
        self.pairs.append(pair)

    async def settle(self) -> None:
        await asyncio.sleep(0.3)

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close(timeout=5)


async def test_crear_y_leer_avisan_solo_con_ids_y_la_relectura_exige_el_dueno(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    inbox = _Inbox()
    await inbox.open(test_db_env)
    try:
        source = "s5a" + uuid.uuid4().hex[:19]
        engine, user, import_id, playlist_id = await _imported(test_db_env, world, [source])
        await inbox.settle()
        other = await _user(test_db_env, world)

        # Creación (`reading`) y paso a `resolving`: dos avisos del mismo par, ambos con ids.
        assert (user, import_id) in inbox.pairs
        assert all(set(json.loads(raw)) == {"user_id", "import_id"} for raw in inbox.raw)

        async with engine.connect() as connection:
            owned = await import_store.read_import_states(connection, [(user, import_id)])
            stolen = await import_store.read_import_states(connection, [(other, import_id)])
        assert [(row.user_id, row.state, row.playlist_id) for row in owned] == [
            (user, "resolving", playlist_id)
        ]
        assert stolen == []
        await engine.dispose()
    finally:
        await inbox.close()


async def test_resolver_un_expediente_avisa_de_su_importacion_y_el_cierre_tambien(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    source = "s5a" + uuid.uuid4().hex[:19]
    engine, user, import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    patched_search["outcome"] = Resolution(
        state=ResolutionState.NEEDS_CHOICE, alternatives=(_candidate("dudoso"),)
    )
    inbox = _Inbox()
    await inbox.open(test_db_env)
    try:
        await _resolver(engine).resolve_queued(resolution_id, cap=100)
        await inbox.settle()
        assert inbox.pairs == [(user, import_id)]

        # Un fallo transitorio no cambia nada visible: sin aviso.
        other_source = "s5a" + uuid.uuid4().hex[:19]
        _, user2, _import2, playlist2 = await _imported(test_db_env, world, [other_source])
        inbox.pairs.clear()
        resolution2 = await _first_resolution(world, playlist2)
        patched_search["outcome"] = Resolution(
            state=ResolutionState.TRANSIENT_FAILURE, failure_kind="RateLimited"
        )
        await _resolver(engine).resolve_queued(resolution2, cap=100)
        await inbox.settle()
        assert inbox.pairs == []
        assert user2 != user

        # El cierre (`resolving` sin pendientes) avisa a su dueño.
        async with engine.begin() as connection:
            closed = await import_store.finish_idle_imports(connection)
        await inbox.settle()
        assert closed >= 1
        assert (user, import_id) in inbox.pairs
    finally:
        await inbox.close()
        await engine.dispose()


async def test_los_picks_de_importacion_son_uno_por_expediente_y_solo_del_dueno(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    sources = ["s5a" + uuid.uuid4().hex[:19] for _ in range(2)]
    engine, user, _import_id, playlist_id = await _imported(test_db_env, world, sources)
    other = await _user(test_db_env, world)
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE match_resolution SET state = 'needs_choice' WHERE id IN "
                "(SELECT resolution_id FROM playlist_item WHERE playlist_id = :p)"
            ),
            {"p": playlist_id},
        )
    expected = {
        row.resolution_id
        for row in await _rows(
            world, "SELECT resolution_id FROM playlist_item WHERE playlist_id = :p", p=playlist_id
        )
    }

    async with engine.connect() as connection:
        picks = await matching_store.list_own_open_picks(connection, user_id=user)
        others = await matching_store.list_own_open_picks(connection, user_id=other)

    assert {pick.resolution_id for pick in picks} == expected and len(picks) == 2
    assert all(pick.track_id is None and pick.variant_key is None for pick in picks)
    assert all(
        pick.display_snapshot is not None
        and pick.display_snapshot["artists"] == ["Artista"]
        and pick.display_snapshot["duration"] == 215_000
        and pick.display_snapshot["title"].startswith("Titulo ")
        for pick in picks
    )
    assert others == []

    # Playlist borrada: el expediente huérfano deja de salir en Descargas.
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE playlist SET deleted_at = now() WHERE id = :p"), {"p": playlist_id}
        )
    async with engine.connect() as connection:
        assert await matching_store.list_own_open_picks(connection, user_id=user) == []
    await engine.dispose()


async def test_caducar_expedientes_avisa_de_cada_importacion_afectada(
    test_db_env: Settings, world: World, patched_search: dict[str, object]
) -> None:
    from datetime import UTC, datetime, timedelta

    source = "s5a" + uuid.uuid4().hex[:19]
    engine, user, import_id, playlist_id = await _imported(test_db_env, world, [source])
    resolution_id = await _first_resolution(world, playlist_id)
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'transient_failure', created_at = :old WHERE id = :r"),
            {"old": datetime.now(UTC) - timedelta(days=2), "r": resolution_id},
        )
    inbox = _Inbox()
    await inbox.open(test_db_env)
    try:
        async with engine.begin() as connection:
            assert await import_store.expire_stale_transient(
                connection, datetime.now(UTC) - timedelta(hours=1)
            ) == 1
        await inbox.settle()
        assert inbox.pairs == [(user, import_id)]
        inbox.pairs.clear()
        async with engine.begin() as connection:
            assert await import_store.expire_stale_transient(
                connection, datetime.now(UTC) - timedelta(hours=1)
            ) == 0
        await inbox.settle()
        assert inbox.pairs == []
    finally:
        await inbox.close()
        await engine.dispose()
