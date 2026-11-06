"""Humo de S4 contra PostgreSQL real: el SQL nuevo de `playlist_import_store` (M20).

No sustituye a T-b: sólo ejecuta una vez cada sentencia nueva con el rol `app`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.library.playlist_import_service import (
    PlaylistImportService,
    TooManyActiveError,
)
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.playlist_import import (
    Completeness,
    ImportedTrack,
    ImportErrorCode,
    PlaylistImportError,
    PlaylistImportResult,
    RetrievalPath,
)
from tests.integration.test_history_routes import World

_PREFIX = "s4-smoke-"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


def _spotify_id() -> str:
    return uuid.uuid4().hex[:22]


def _url(playlist_id: str) -> str:
    return f"spotify:playlist:{playlist_id}"


def _track(position: int, source_id: str) -> ImportedTrack:
    return ImportedTrack(
        position=position,
        title=f"Titulo {source_id[:4]}",
        artists=("Artista",),
        album="Album",
        duration_ms=215_400,
        explicit=False,
        source_track_id=source_id,
        source_uri=f"spotify:track:{source_id}",
    )


def _result(playlist_id: str, tracks: tuple[ImportedTrack, ...]) -> PlaylistImportResult:
    return PlaylistImportResult(
        source="spotify",
        source_id=playlist_id,
        name="Mi lista",
        name_truncated=False,
        description=None,
        description_truncated=False,
        owner_name="Alguien",
        revision_id="rev-1",
        declared_total=len(tracks) + 2,
        tracks=tracks,
        skipped_local=1,
        skipped_episode=1,
        is_personalized_mix=False,
        completeness=Completeness.COMPLETE,
        retrieval_path=RetrievalPath.GRAPHQL,
        pages_read=1,
        fetched_at=datetime.now(UTC),
    )


class _Provider:
    def __init__(self, result: PlaylistImportResult | None, error: ImportErrorCode | None = None):
        self._result = result
        self._error = error

    async def read_playlist_head(self, source_id: str):  # pragma: no cover - no se usa
        raise AssertionError

    async def read_playlist(self, source_id: str) -> PlaylistImportResult:
        if self._error is not None:
            raise PlaylistImportError(self._error)
        assert self._result is not None
        return self._result


async def _user(settings: Settings, world: World) -> uuid.UUID:
    name = f"{_PREFIX}{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42",
                role=Role.LISTENER),
        TEST_KEYRING,
    )
    world.user_ids.append(user_id)
    return user_id


async def _scalar(world: World, sql: str, **params):
    async with world.engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        params = {"u": seeded.user_ids}
        for sql in (
            "DELETE FROM playlist_import WHERE user_id = ANY(:u)",
            "DELETE FROM playlist_item WHERE playlist_id IN "
            "(SELECT id FROM playlist WHERE user_id = ANY(:u))",
            "DELETE FROM playlist WHERE user_id = ANY(:u)",
            "DELETE FROM match_resolution WHERE source_reference LIKE 'spotify:track:s4smoke%'",
        ):
            await connection.execute(text(sql), params if ":u" in sql else {})
    await seeded.cleanup()


async def test_crea_en_orden_reutiliza_mapeo_ajeno_y_abre_expediente_propio(
    test_db_env: Settings, world: World
) -> None:
    track = await world.track()
    owner_a = await _user(test_db_env, world)
    owner_b = await _user(test_db_env, world)
    known, fresh = "s4smoke" + uuid.uuid4().hex[:15], "s4smoke" + uuid.uuid4().hex[:15]
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO match_resolution (id, track_id, target_title, target_artists, "
                "source_reference, request_kind, requested_by_user_id, state) "
                "VALUES (gen_random_uuid(), :t, 'x', '[]'::jsonb, :ref, 'import', :u, 'resolved_auto')"
            ),
            {"t": track, "ref": f"spotify:track:{known}", "u": owner_a},
        )
    playlist_id = _spotify_id()
    result = _result(playlist_id, (_track(0, known), _track(1, fresh), _track(2, known)))
    engine = create_app_engine(test_db_env)
    service = PlaylistImportService(engine, _Provider(result))

    record = await service.start(
        owner_b, _url(playlist_id), download=False, allow_duplicate=False, can_download=False
    )
    assert record.state == "reading"
    with pytest.raises(TooManyActiveError):
        await service.start(
            owner_b, _url(_spotify_id()), download=False, allow_duplicate=False, can_download=False
        )
    assert await service.run_reading(record.id) == "resolving"

    async with world.engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT i.position, i.track_id, r.state, r.requested_by_user_id, "
                    "r.target_duration_s, r.id AS rid FROM playlist_item i "
                    "JOIN match_resolution r ON r.id = i.resolution_id "
                    "JOIN playlist p ON p.id = i.playlist_id WHERE p.user_id = :u "
                    "ORDER BY i.position"
                ),
                {"u": owner_b},
            )
        ).all()
    assert [row.position for row in rows] == [0, 1, 2]
    assert rows[0].track_id == track and rows[2].track_id == track and rows[1].track_id is None
    assert rows[1].state == "queued" and rows[1].requested_by_user_id == owner_b
    assert rows[1].target_duration_s == 215
    assert rows[0].rid == rows[2].rid
    shown = await service.get(owner_b, record.id)
    assert shown is not None and shown.counts.matched == 2 and shown.counts.pending == 1
    assert shown.skipped_local == 1 and shown.playlist_id is not None
    assert await service.get(owner_a, record.id) is None
    again = await service.start(
        owner_b, _url(playlist_id), download=False, allow_duplicate=True, can_download=False
    )
    assert again.state == "reading"
    assert {r.id for r in await service.list_imports(owner_b, active_only=True)} == {record.id, again.id}
    await engine.dispose()


async def test_lectura_fallida_no_deja_playlist_ni_expedientes(
    test_db_env: Settings, world: World
) -> None:
    owner = await _user(test_db_env, world)
    playlist_id = _spotify_id()
    engine = create_app_engine(test_db_env)
    service = PlaylistImportService(
        engine, _Provider(None, error=ImportErrorCode.INCOMPLETE_RESULT)
    )
    record = await service.start(
        owner, _url(playlist_id), download=False, allow_duplicate=False, can_download=False
    )
    assert await service.run_reading(record.id) == "failed"
    failed = await service.get(owner, record.id)
    assert failed is not None and failed.failure_class == "incomplete"
    assert failed.playlist_id is None
    assert await _scalar(
        world, "SELECT count(*) FROM playlist WHERE user_id = :u", u=owner
    ) == 0
    await engine.dispose()
