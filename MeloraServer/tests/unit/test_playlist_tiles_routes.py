"""Teselas de playlist cableadas en los cuatro productores del resumen (M28 S2b)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import playlists as playlists_module
from melora.interfaces.http.routes import recently_played as recent_module
from melora.library.models import PlaylistSummary, WriteOutcome, WriteStatus
from melora.playback.history_store import HistoryListen
from tests.unit.test_artwork_route_wiring import (
    _NOW,
    _Engine,
    _FakeRefs,
    _http,
    _no_browse_ids,
    _Permissions,
    _ref,
    _serving,
)

_PLAYLIST_ID = uuid.uuid4()
_SUMMARY = PlaylistSummary(
    id=_PLAYLIST_ID, name="Gym", description=None, track_count=2,
    created_at=_NOW, updated_at=_NOW, revision=3,
)


class _ManagePermissions(_Permissions):
    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return EffectivePermissions(
            permissions=frozenset({Permission.PLAYBACK_USE, Permission.PLAYLISTS_MANAGE_OWN}), version=1
        )


class _WritableEngine(_Engine):
    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield object()


def _app(artwork_refs: _FakeRefs | None) -> FastAPI:
    app = FastAPI()
    app.include_router(
        playlists_module.build_playlists_router(
            _WritableEngine(), _Permissions(), RefreshSessionRateLimiter(),  # type: ignore[arg-type]
            artwork=None if artwork_refs is None else _serving(artwork_refs),
        )
    )
    app.state.permission_store = _ManagePermissions()
    return app


def _tile_ids(summary_body: dict[str, object]) -> list[str]:
    return [str(tile["artwork_id"]) for tile in summary_body["artwork_tiles"]]  # type: ignore[attr-defined]


async def _list_reads(connection, user_id):  # type: ignore[no-untyped-def]
    return [_SUMMARY]


async def test_list_emits_the_tiles_of_each_playlist_and_touches_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tile = _ref()
    refs = _FakeRefs(playlist_tiles={_PLAYLIST_ID: [tile]})
    monkeypatch.setattr(playlists_module, "list_playlists", _list_reads)
    async with _http(_app(refs)) as client:
        items = (await client.get("/api/v1/me/playlists")).json()["items"]

    assert _tile_ids(items[0]) == [str(tile.artwork_id)]
    assert refs.tile_calls == [[_PLAYLIST_ID]]
    assert refs.touched == [[tile.artwork_id]]


async def test_list_without_playlists_does_not_query_tiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing(connection, user_id):  # type: ignore[no-untyped-def]
        return []

    refs = _FakeRefs()
    monkeypatch.setattr(playlists_module, "list_playlists", nothing)
    async with _http(_app(refs)) as client:
        body = (await client.get("/api/v1/me/playlists")).json()

    assert body == {"items": []} and refs.tile_calls == []


async def test_list_without_serving_emits_empty_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playlists_module, "list_playlists", _list_reads)
    async with _http(_app(None)) as client:
        items = (await client.get("/api/v1/me/playlists")).json()["items"]

    assert items[0]["artwork_tiles"] == []


async def test_detail_emits_the_tiles_in_the_same_single_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from melora.library.models import PlaylistDetail

    tile = _ref()
    refs = _FakeRefs(playlist_tiles={_PLAYLIST_ID: [tile]})

    async def get_detail(connection, user_id, wanted):  # type: ignore[no-untyped-def]
        return PlaylistDetail(_SUMMARY, [])

    from tests.unit.test_artwork_route_wiring import _patch_track_reads

    _patch_track_reads(monkeypatch, playlists_module)
    monkeypatch.setattr(playlists_module, "get_playlist", get_detail)
    async with _http(_app(refs)) as client:
        body = (await client.get(f"/api/v1/me/playlists/{_PLAYLIST_ID}")).json()

    assert _tile_ids(body["playlist"]) == [str(tile.artwork_id)]
    assert refs.tile_calls == [[_PLAYLIST_ID]]


async def test_patch_emits_the_tiles_so_renaming_keeps_the_cover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tile = _ref()
    refs = _FakeRefs(playlist_tiles={_PLAYLIST_ID: [tile]})

    async def update(connection, user_id, playlist_id, changes, expected_revision):  # type: ignore[no-untyped-def]
        return WriteOutcome(WriteStatus.OK, playlist=_SUMMARY)

    monkeypatch.setattr(playlists_module, "update_playlist", update)
    async with _http(_app(refs)) as client:
        response = await client.patch(
            f"/api/v1/me/playlists/{_PLAYLIST_ID}", json={"name": "Otro"}, headers={"If-Match": '"3"'}
        )

    assert response.status_code == 200
    assert _tile_ids(response.json()) == [str(tile.artwork_id)]
    assert refs.tile_calls == [[_PLAYLIST_ID]]
    assert refs.touched == [[tile.artwork_id]]


async def test_patch_answers_200_without_tiles_when_the_tile_load_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from melora.platform.errors import DatabaseUnavailableError

    class _FailingRefs(_FakeRefs):
        async def resolve_playlist_tiles(self, user_id, playlist_ids, scan_limit):  # type: ignore[no-untyped-def]
            raise DatabaseUnavailableError("llavero caído")

    async def update(connection, user_id, playlist_id, changes, expected_revision):  # type: ignore[no-untyped-def]
        return WriteOutcome(WriteStatus.OK, playlist=_SUMMARY)

    monkeypatch.setattr(playlists_module, "update_playlist", update)
    async with _http(_app(_FailingRefs())) as client:
        response = await client.patch(
            f"/api/v1/me/playlists/{_PLAYLIST_ID}", json={"name": "Otro"}, headers={"If-Match": '"3"'}
        )

    assert response.status_code == 200
    assert response.json()["artwork_tiles"] == []
    assert response.headers["ETag"] == '"3"'


async def test_patch_that_fails_does_not_query_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    refs = _FakeRefs()

    async def update(connection, user_id, playlist_id, changes, expected_revision):  # type: ignore[no-untyped-def]
        return WriteOutcome(WriteStatus.NOT_FOUND)

    monkeypatch.setattr(playlists_module, "update_playlist", update)
    async with _http(_app(refs)) as client:
        response = await client.patch(
            f"/api/v1/me/playlists/{_PLAYLIST_ID}", json={"name": "Otro"}, headers={"If-Match": '"3"'}
        )

    assert response.status_code == 404 and refs.tile_calls == []


async def test_create_emits_empty_tiles_without_querying(monkeypatch: pytest.MonkeyPatch) -> None:
    refs = _FakeRefs(playlist_tiles={_PLAYLIST_ID: [_ref()]})

    async def create(connection, user_id, name, description, track_id, *, max_playlists):  # type: ignore[no-untyped-def]
        return WriteOutcome(WriteStatus.OK, playlist=_SUMMARY)

    monkeypatch.setattr(playlists_module, "create_playlist", create)
    async with _http(_app(refs)) as client:
        response = await client.post("/api/v1/me/playlists", json={"name": "Gym"})

    assert response.status_code == 201
    assert response.json()["artwork_tiles"] == []
    assert refs.tile_calls == []


async def test_patch_without_serving_emits_empty_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    async def update(connection, user_id, playlist_id, changes, expected_revision):  # type: ignore[no-untyped-def]
        return WriteOutcome(WriteStatus.OK, playlist=_SUMMARY)

    monkeypatch.setattr(playlists_module, "update_playlist", update)
    async with _http(_app(None)) as client:
        response = await client.patch(
            f"/api/v1/me/playlists/{_PLAYLIST_ID}", json={"name": "Otro"}, headers={"If-Match": '"3"'}
        )

    assert response.json()["artwork_tiles"] == []


def _recently_played_app(
    monkeypatch: pytest.MonkeyPatch, refs: _FakeRefs | None
) -> FastAPI:
    listen = HistoryListen(
        listen_id=uuid.uuid4(), track_id=uuid.uuid4(), started_at=_NOW,
        context_kind="playlist", context_id=str(_PLAYLIST_ID), external_album_title=None,
    )

    async def history(connection, user_id, *, window_start_at, cursor, limit):  # type: ignore[no-untyped-def]
        return [listen]

    async def metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        return {}

    async def nothing(connection, ids):  # type: ignore[no-untyped-def]
        return {}

    async def playlists(connection, user_id, playlist_ids):  # type: ignore[no-untyped-def]
        return [_SUMMARY]

    monkeypatch.setattr(recent_module, "list_history", history)
    monkeypatch.setattr(recent_module, "load_local_track_metadata", metadata)
    monkeypatch.setattr(recent_module, "load_albums_with_primary_artist", nothing)
    monkeypatch.setattr(recent_module, "load_visible_artist_summaries", nothing)
    monkeypatch.setattr(recent_module, "browse_ids_by_album_id", _no_browse_ids)
    monkeypatch.setattr(recent_module, "list_playlists_by_ids", playlists)
    app = FastAPI()
    app.include_router(
        recent_module.build_recently_played_router(
            _Engine(), clock=lambda: _NOW,  # type: ignore[arg-type]
            artwork=None if refs is None else _serving(refs),
        )
    )
    return app


async def test_recently_played_emits_playlist_tiles_in_the_single_existing_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tile = _ref()
    refs = _FakeRefs(playlist_tiles={_PLAYLIST_ID: [tile]})
    async with _http(_recently_played_app(monkeypatch, refs)) as client:
        items = (await client.get("/api/v1/me/recently-played")).json()["items"]

    assert _tile_ids(items[0]["playlist"]) == [str(tile.artwork_id)]
    assert refs.tile_calls == [[_PLAYLIST_ID]]
    assert refs.touched == [[tile.artwork_id]]


async def test_recently_played_without_serving_emits_empty_tiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _http(_recently_played_app(monkeypatch, None)) as client:
        items = (await client.get("/api/v1/me/recently-played")).json()["items"]

    assert items[0]["playlist"]["artwork_tiles"] == []
