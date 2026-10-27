"""Conversión de arranque de guardados antiguos, sin base de datos (D-257 S6).

Motor, proveedor, carátulas y funciones de escritura son dobles; lo que importa aquí es
quién llama a qué, con qué fecha, y que nada se borre si no se pudo copiar. La base real
(grants, transacción, carrera) es de T4.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from melora.audit.entry import ActorKind, AuditAction
from melora.catalog.album_import import (
    AlbumImportResult,
    AlbumNotImportableError,
    AlbumProviderUnavailableError,
)
from melora.interfaces.http import app as app_module
from melora.identity.permissions import Role
from melora.library import external_album_save
from melora.library import saved_album_conversion as module
from melora.library.saved_album_conversion import SavedAlbumConversion
from melora.providers.catalog import (
    OFFICIAL_AUDIO_VIDEO_TYPE,
    AlbumDetail,
    ArtistRef,
    CandidateTrack,
    ImageRef,
)

_USER = uuid.uuid4()
_ALBUM_ID = uuid.uuid4()
_ROW_ARTWORK = uuid.uuid4()
_COVER = uuid.uuid4()
_SAVED_AT = datetime(2025, 3, 1, 9, 30, tzinfo=timezone.utc)
_IMAGES = (ImageRef("https://lh3.googleusercontent.com/x", 544, 544),)


def _browse(n: int) -> str:
    return f"MPREb_row{n}"


def _row(n: int, *, artwork: uuid.UUID | None = _ROW_ARTWORK, saved_at: datetime = _SAVED_AT) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        user_id=_USER,
        browse_id=_browse(n),
        title=f"Disco {n}",
        artist_name="Banda",
        artwork_id=artwork,
        saved_at=saved_at,
    )


def _album(browse_id: str) -> AlbumDetail:
    return AlbumDetail(
        browse_id=browse_id,
        title="Disco",
        artists=(ArtistRef("Banda"),),
        images=_IMAGES,
        tracks=(
            CandidateTrack(
                video_id="vid1",
                title="Pista",
                artists=(ArtistRef("Banda"),),
                duration_s=200,
                video_type=OFFICIAL_AUDIO_VIDEO_TYPE,
            ),
        ),
    )


class _Connection:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def execute(self, statement: object, params: dict[str, Any] | None = None) -> Any:
        if statement is module._SELECT_LEGACY_ROWS_SQL:
            return list(self._world.rows)
        assert statement is module._FILL_ALBUM_ARTWORK_SQL
        self._world.events.append(("fill_artwork", params))
        return None


class _Context:
    def __init__(self, world: _World, *, transactional: bool) -> None:
        self._world = world
        self._transactional = transactional

    async def __aenter__(self) -> _Connection:
        if self._transactional:
            self._world.events.append(("begin", None))
        return _Connection(self._world)

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _Engine:
    def __init__(self, world: _World) -> None:
        self._world = world

    def connect(self) -> _Context:
        return _Context(self._world, transactional=False)

    def begin(self) -> _Context:
        return _Context(self._world, transactional=True)


class _World:
    """Estado compartido de los dobles: lo escrito queda en `events`."""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.events: list[tuple[str, Any]] = []
        self.existing: dict[str, uuid.UUID] = {}
        self.fetches: dict[str, Any] = {}
        self.fetch_calls: list[str] = []
        self.budget_left = 100
        self.cover_calls = 0
        self.audits: list[Any] = []
        self.write_import_calls = 0
        self.written_ids: list[uuid.UUID] = []

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


class _Reader:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def fetch_album_for_refresh(self, *, browse_id: str) -> Any:
        self._world.fetch_calls.append(browse_id)
        return self._world.fetches[browse_id]


class _Covers:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def register_source(self, images: Any, kind: str) -> uuid.UUID:
        assert kind == "cover"
        self._world.cover_calls += 1
        return _COVER


class _Budget:
    def __init__(self, world: _World) -> None:
        self._world = world

    def try_acquire(self) -> bool:
        if self._world.budget_left <= 0:
            return False
        self._world.budget_left -= 1
        return True


def _fetched(status: str, album: AlbumDetail | None = None, resolved: bool = True) -> Any:
    return SimpleNamespace(status=status, album=album, audio_versions_resolved=resolved)


@pytest.fixture
def make(monkeypatch: pytest.MonkeyPatch):
    def build(rows: list[Any]) -> tuple[SavedAlbumConversion, _World]:
        world = _World(rows)

        async def find_imported_album(connection: Any, browse_id: str) -> uuid.UUID | None:
            return world.existing.get(browse_id)

        async def write_album_import(connection: Any, plan: Any, *, artwork_id: Any) -> Any:
            world.write_import_calls += 1
            world.events.append(("write_import", (plan.browse_id, artwork_id)))
            return AlbumImportResult(_ALBUM_ID, True, 1, 0)

        async def write_minimal_album_copy(connection: Any, **kwargs: Any) -> Any:
            world.events.append(("write_minimal", kwargs))
            return AlbumImportResult(_ALBUM_ID, True, 0, 0)

        async def put_saved_album_at(
            connection: Any, user_id: Any, album_id: Any, saved_at: datetime
        ) -> None:
            world.events.append(("save", (user_id, album_id, saved_at)))

        async def delete_external_save(connection: Any, user_id: Any, browse_id: str) -> None:
            world.events.append(("delete_legacy", (user_id, browse_id)))

        async def load_audit_actor(connection: Any, *, user_id: Any, session_id: Any) -> Any:
            return SimpleNamespace(user_id=user_id, display_name="Ana", role=Role.LISTENER)

        async def record(connection: Any, entry: Any) -> None:
            world.audits.append(entry)

        monkeypatch.setattr(module, "find_imported_album", find_imported_album)
        monkeypatch.setattr(module, "write_album_import", write_album_import)
        monkeypatch.setattr(module, "write_minimal_album_copy", write_minimal_album_copy)
        monkeypatch.setattr(module, "put_saved_album_at", put_saved_album_at)
        monkeypatch.setattr(module, "delete_external_save", delete_external_save)
        monkeypatch.setattr(module, "load_audit_actor", load_audit_actor)
        monkeypatch.setattr(module.audit_store, "record", record)
        conversion = SavedAlbumConversion(
            _Engine(world), _Reader(world), _Covers(world), _Budget(world)
        )
        return conversion, world

    return build


async def test_existing_copy_makes_no_provider_call_and_keeps_original_date(make) -> None:
    conversion, world = make([_row(1)])
    world.existing[_browse(1)] = _ALBUM_ID

    report = await conversion.run_once()

    assert (report.converted, report.skipped, report.failed) == (1, 0, 0)
    assert world.fetch_calls == []
    assert world.budget_left == 100
    assert ("save", (_USER, _ALBUM_ID, _SAVED_AT)) in world.events
    assert ("delete_legacy", (_USER, _browse(1))) in world.events
    assert world.audits == []


async def test_existing_copy_takes_row_artwork_only_through_the_is_null_update(make) -> None:
    conversion, world = make([_row(1), _row(2, artwork=None)])
    world.existing[_browse(1)] = _ALBUM_ID
    world.existing[_browse(2)] = _ALBUM_ID

    await conversion.run_once()

    fills = [params for name, params in world.events if name == "fill_artwork"]
    assert fills == [{"artwork_id": _ROW_ARTWORK, "album_id": _ALBUM_ID}]
    assert "artwork_id IS NULL" in str(module._FILL_ALBUM_ARTWORK_SQL)


async def test_no_copy_and_ok_imports_audits_as_system_with_owner_as_subject(make) -> None:
    conversion, world = make([_row(1)])
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))

    report = await conversion.run_once()

    assert report.converted == 1
    assert world.fetch_calls == [_browse(1)]
    assert world.cover_calls == 1
    assert ("write_import", (_browse(1), _COVER)) in world.events
    assert len(world.audits) == 1
    entry = world.audits[0]
    assert entry.action is AuditAction.CATALOG_ALBUM_IMPORT_CREATED
    assert entry.actor.kind is ActorKind.SYSTEM
    assert entry.actor.user_id is None
    assert entry.target_user.user_id == _USER
    names = world.names()
    assert names.index("write_import") < names.index("save") < names.index("delete_legacy")
    assert ("save", (_USER, _ALBUM_ID, _SAVED_AT)) in world.events


async def test_race_lost_import_reuses_album_without_audit(make, monkeypatch) -> None:
    conversion, world = make([_row(1)])
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))

    async def lost(connection: Any, plan: Any, *, artwork_id: Any) -> Any:
        return AlbumImportResult(_ALBUM_ID, False, 0, 0)

    monkeypatch.setattr(module, "write_album_import", lost)

    report = await conversion.run_once()

    assert report.converted == 1
    assert world.audits == []
    assert "delete_legacy" in world.names()


@pytest.mark.parametrize("status", ["unavailable", "rate_limited"])
async def test_unavailable_writes_and_deletes_nothing_and_other_rows_go_on(make, status) -> None:
    conversion, world = make([_row(1), _row(2)])
    world.fetches[_browse(1)] = _fetched(status)
    world.fetches[_browse(2)] = _fetched("ok", _album(_browse(2)))

    report = await conversion.run_once()

    assert (report.converted, report.skipped) == (1, 1)
    assert ("delete_legacy", (_USER, _browse(1))) not in world.events
    assert ("delete_legacy", (_USER, _browse(2))) in world.events
    assert all(call[0] != _browse(1) for name, call in world.events if name == "save")


async def test_budget_exhausted_stops_the_run_and_touches_nothing(make) -> None:
    conversion, world = make([_row(1), _row(2)])
    world.budget_left = 0

    report = await conversion.run_once()

    assert report.budget_exhausted is True
    assert report.converted == 0
    assert world.fetch_calls == []
    assert world.events == []


async def test_budget_exhausted_mid_run_keeps_what_was_converted(make) -> None:
    conversion, world = make([_row(1), _row(2)])
    world.budget_left = 1
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))

    report = await conversion.run_once()

    assert (report.converted, report.budget_exhausted) == (1, True)
    assert world.fetch_calls == [_browse(1)]


@pytest.mark.parametrize(
    "rejection", [AlbumNotImportableError("x"), AlbumProviderUnavailableError("x")]
)
async def test_importer_rejection_skips_the_row(make, monkeypatch, rejection) -> None:
    conversion, world = make([_row(1), _row(2)])
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))
    world.fetches[_browse(2)] = _fetched("ok", _album(_browse(2)))
    real_plan = module.plan_album_import

    def plan(album: AlbumDetail, *, audio_versions_resolved: bool) -> Any:
        if album.browse_id == _browse(1):
            raise rejection
        return real_plan(album, audio_versions_resolved=audio_versions_resolved)

    monkeypatch.setattr(module, "plan_album_import", plan)

    report = await conversion.run_once()

    assert (report.converted, report.skipped) == (1, 1)
    assert ("delete_legacy", (_USER, _browse(1))) not in world.events


async def test_failed_substitution_with_a_video_is_skipped_by_the_real_planner(make) -> None:
    conversion, world = make([_row(1)])
    video = AlbumDetail(
        browse_id=_browse(1),
        title="Disco",
        artists=(ArtistRef("Banda"),),
        tracks=(
            CandidateTrack(
                video_id="vid1", title="Pista", artists=(ArtistRef("Banda"),), duration_s=200
            ),
        ),
    )
    world.fetches[_browse(1)] = _fetched("ok", video, resolved=False)

    report = await conversion.run_once()

    assert (report.converted, report.skipped) == (0, 1)
    assert world.events == []


async def test_unexpected_error_in_one_row_does_not_block_the_rest(make, monkeypatch) -> None:
    conversion, world = make([_row(1), _row(2)])
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))
    world.fetches[_browse(2)] = _fetched("ok", _album(_browse(2)))
    original = module.write_album_import

    async def flaky(connection: Any, plan: Any, *, artwork_id: Any) -> Any:
        if plan.browse_id == _browse(1):
            raise RuntimeError("boom")
        return await original(connection, plan, artwork_id=artwork_id)

    monkeypatch.setattr(module, "write_album_import", flaky)

    report = await conversion.run_once()

    assert (report.converted, report.failed) == (1, 1)
    assert ("delete_legacy", (_USER, _browse(1))) not in world.events


async def test_not_found_writes_minimal_copy_with_row_data_and_audits(make) -> None:
    conversion, world = make([_row(1)])
    world.fetches[_browse(1)] = _fetched("not_found")

    report = await conversion.run_once()

    assert report.converted == 1
    minimal = [params for name, params in world.events if name == "write_minimal"]
    assert minimal == [
        {
            "browse_id": _browse(1),
            "title": "Disco 1",
            "artist_name": "Banda",
            "artwork_id": _ROW_ARTWORK,
        }
    ]
    assert world.cover_calls == 0
    assert world.write_import_calls == 0
    assert len(world.audits) == 1
    assert ("save", (_USER, _ALBUM_ID, _SAVED_AT)) in world.events
    assert "delete_legacy" in world.names()


async def test_not_found_minimal_copy_rejected_leaves_the_row(make, monkeypatch) -> None:
    conversion, world = make([_row(1)])
    world.fetches[_browse(1)] = _fetched("not_found")

    async def rejected(connection: Any, **kwargs: Any) -> Any:
        raise AlbumNotImportableError("sin artista")

    monkeypatch.setattr(module, "write_minimal_album_copy", rejected)

    report = await conversion.run_once()

    assert (report.converted, report.skipped) == (0, 1)
    assert "delete_legacy" not in world.names()


async def test_rows_are_processed_in_query_order_and_query_orders_by_age() -> None:
    assert "ORDER BY saved_at, id" in str(module._SELECT_LEGACY_ROWS_SQL)


async def test_daily_cap_is_never_consulted(make, monkeypatch) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("la conversión no pasa por el tope diario")

    monkeypatch.setattr(external_album_save, "_ensure_under_cap", forbidden)
    monkeypatch.setattr(external_album_save, "import_and_save", forbidden)
    conversion, world = make([_row(1)])
    world.fetches[_browse(1)] = _fetched("ok", _album(_browse(1)))

    report = await conversion.run_once()

    assert report.converted == 1
    assert report.failed == 0


async def test_startup_task_does_not_wait_for_the_conversion() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class _Slow:
        async def run_once(self) -> Any:
            started.set()
            await release.wait()
            return module.ConversionReport()

    app = SimpleNamespace(state=SimpleNamespace(saved_album_conversion=_Slow()))

    task = app_module._start_saved_album_conversion(app)  # type: ignore[arg-type]

    assert task is not None
    assert not task.done()
    await asyncio.wait_for(started.wait(), timeout=2)
    assert not task.done()
    release.set()
    await asyncio.wait_for(task, timeout=2)


async def test_startup_without_conversion_starts_nothing() -> None:
    app = SimpleNamespace(state=SimpleNamespace(saved_album_conversion=None))
    assert app_module._start_saved_album_conversion(app) is None  # type: ignore[arg-type]


async def test_startup_task_swallows_a_failing_conversion() -> None:
    class _Broken:
        async def run_once(self) -> Any:
            raise RuntimeError("boom")

    await app_module._run_saved_album_conversion(_Broken())  # type: ignore[arg-type]


def test_app_with_refresh_budget_zero_still_has_a_conversion_with_its_own_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_ALBUM_REFRESH_HOURLY_BUDGET", "0")

    app = app_module.create_app()

    conversion = app.state.saved_album_conversion
    assert isinstance(conversion, SavedAlbumConversion)
    assert conversion._budget._max_attempts == module.CONVERSION_READS_PER_HOUR == 30
