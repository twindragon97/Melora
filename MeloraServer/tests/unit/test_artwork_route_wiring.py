"""Cableado del objeto `artwork` en catálogo, biblioteca y `recently_played` (M27 S8b).

Sin base: la resolución es un doble que cuenta consultas por tipo y que guarda lo que
recibe `touch`. El llavero es real: el ticket de la URL se verifica con el usuario y la
sesión **de la petición**, que es lo que impide reutilizar un cuerpo entre sesiones.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import (
    AlbumDetail,
    AlbumSummary,
    AlbumTrack,
    AlbumWithPrimaryArtist,
    ArtistPage,
    ArtistSummary,
    TrackArtistRef,
    VariantFields,
)
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.list_bulk import NO_BULK
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import catalog as catalog_module
from melora.interfaces.http.routes import library as library_module
from melora.interfaces.http.routes import recently_played as recent_module
from melora.interfaces.http.track_row import RowAvailability
from melora.library.followed_artist_store import FollowedArtist
from melora.library.like_store import LikedTrack
from melora.library.models import TrackUserState
from melora.library.saved_album_store import SavedAlbum
from melora.media.artwork_refs import ArtworkRef, TrackArtworkRefs
from melora.media.ticket import MediaResource, verify_media_ticket
from melora.platform.keyring import Keyring
from melora.playback.history_store import HistoryListen

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 26, 10, 0, 0, tzinfo=UTC)
_USER = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER, session_id=_SESSION_ID, role="listener", remember_device=False
)


def _ref(inherited: str = "none") -> ArtworkRef:
    return ArtworkRef(uuid.uuid4(), "available", "LEHV6nWB2yk8pyo0adR*.7kCMdnj", inherited)  # type: ignore[arg-type]


@dataclass
class _FakeRefs:
    """Cuenta las consultas por tipo y guarda cada `touch`."""

    tracks: dict[uuid.UUID, TrackArtworkRefs] = field(default_factory=dict)
    albums: dict[uuid.UUID, ArtworkRef | None] = field(default_factory=dict)
    artists: dict[uuid.UUID, ArtworkRef | None] = field(default_factory=dict)
    track_calls: list[tuple[list[uuid.UUID], uuid.UUID | None]] = field(default_factory=list)
    album_calls: list[list[uuid.UUID]] = field(default_factory=list)
    artist_calls: list[list[uuid.UUID]] = field(default_factory=list)
    touched: list[list[uuid.UUID]] = field(default_factory=list)

    async def resolve_for_tracks(self, track_ids, *, pinned_album_id=None):  # type: ignore[no-untyped-def]
        self.track_calls.append((list(track_ids), pinned_album_id))
        return {i: self.tracks[i] for i in track_ids if i in self.tracks}

    async def resolve_for_albums(self, album_ids):  # type: ignore[no-untyped-def]
        self.album_calls.append(list(album_ids))
        return {i: self.albums[i] for i in album_ids if i in self.albums}

    async def resolve_for_artists(self, artist_ids):  # type: ignore[no-untyped-def]
        self.artist_calls.append(list(artist_ids))
        return {i: self.artists[i] for i in artist_ids if i in self.artists}

    async def touch(self, artwork_ids):  # type: ignore[no-untyped-def]
        self.touched.append(list(artwork_ids))

    def total_queries(self) -> int:
        return len(self.track_calls) + len(self.album_calls) + len(self.artist_calls)


def _serving(refs: _FakeRefs) -> ArtworkServing:
    return ArtworkServing(refs, lambda: _KEYRING, clock=lambda: _NOW)  # type: ignore[arg-type]


def _assert_signed_for_request(body: dict[str, object], ref: ArtworkRef) -> None:
    assert body["artwork_id"] == str(ref.artwork_id)
    assert body["state"] == "available" and body["inherited"] == ref.inherited
    assert set(body) == {"artwork_id", "state", "blurhash", "inherited", "url", "expires_at"}
    ticket = parse_qs(urlsplit(str(body["url"])).query)["ticket"][0]
    claims = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(ref.artwork_id),
        expected_profile="original",
        now=_NOW,
    )
    # El firmante es el de la petición, no uno global ni de otra sesión.
    assert (claims.user_id, claims.session_id) == (_USER, _SESSION_ID)
    assert "{profile}" in str(body["url"])


def _http(app: FastAPI) -> httpx.AsyncClient:
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


# --- catálogo: listado de artistas --------------------------------------------


async def test_catalog_artists_list_returns_object_or_null_with_one_query_and_one_touch() -> None:
    with_art = ArtistSummary(id=uuid.uuid4(), name="Con", disambiguation=None)
    without = ArtistSummary(id=uuid.uuid4(), name="Sin", disambiguation=None)
    ref = _ref()
    refs = _FakeRefs(artists={with_art.id: ref})

    class _Store:
        async def list_artists(self, *, limit, cursor):  # type: ignore[no-untyped-def]
            return ArtistPage(items=(with_art, without), next_cursor=None)

    app = FastAPI()
    app.include_router(
        catalog_module.build_catalog_router(
            _Store(), SimpleNamespace(), _Engine(), artwork=_serving(refs)  # type: ignore[arg-type]
        )
    )
    async with _http(app) as client:
        response = await client.get("/api/v1/artists")

    items = response.json()["items"]
    _assert_signed_for_request(items[0]["artwork"], ref)
    assert items[1]["artwork"] is None
    assert refs.artist_calls == [[with_art.id, without.id]] and refs.total_queries() == 1
    assert refs.touched == [[ref.artwork_id]]


# --- catálogo: página de álbum ------------------------------------------------


def _album_with_tracks(track_ids: list[uuid.UUID]) -> AlbumDetail:
    variant = VariantFields("original", "unknown", "", None, True)
    return AlbumDetail(
        id=_ALBUM_ID,
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=len(track_ids),
        tracks=tuple(
            AlbumTrack(
                id=track_id,
                title=f"Pista {number}",
                disc_no=1,
                track_no=number,
                duration_ms=1000,
                variant=variant,
                variant_key="k",
                availability=TrackAvailability.METADATA_ONLY,
                playable_asset=None,
                artists=(TrackArtistRef(uuid.uuid4(), "A", "primary", 0),),
            )
            for number, track_id in enumerate(track_ids, start=1)
        ),
    )


_ALBUM_ID = uuid.uuid4()


async def test_catalog_album_page_wires_album_and_tracks_pinned_to_this_album(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    album_ref, track_ref = _ref(), _ref("album")
    refs = _FakeRefs(
        tracks={
            first: TrackArtworkRefs(track=track_ref, album=album_ref),
            second: TrackArtworkRefs(track=None, album=album_ref),
        },
        albums={_ALBUM_ID: album_ref},
    )

    @asynccontextmanager
    async def versioned(engine, *, user_id):  # type: ignore[no-untyped-def]
        yield object(), 7

    async def saved_at(connection, user_id, album_id):  # type: ignore[no-untyped-def]
        return None

    async def states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        return {i: TrackUserState(is_liked=False, added_at=None, in_library=False) for i in track_ids}

    async def acquisition(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        return OwnTrackAcquisitionStates(active_job_states={}, previously_failed_track_ids=frozenset())

    async def picks(connection, *, user_id, track_ids):  # type: ignore[no-untyped-def]
        return frozenset()

    async def batch_items(connection, *, user_id, track_ids):  # type: ignore[no-untyped-def]
        return {}

    async def paused(connection, *, user_id):  # type: ignore[no-untyped-def]
        return False

    async def bulk(connection, *, user_id, source):  # type: ignore[no-untyped-def]
        return NO_BULK

    for name, fake in (
        ("versioned_read", versioned),
        ("saved_at_of_album", saved_at),
        ("load_user_states", states),
        ("read_own_track_acquisition_states_on", acquisition),
        ("find_pending_track_ids", picks),
        ("find_own_live_items_by_track", batch_items),
        ("read_is_paused", paused),
        ("load_list_bulk_info", bulk),
    ):
        monkeypatch.setattr(catalog_module, name, fake)

    class _Store:
        async def get_album_with_tracks(self, album_id):  # type: ignore[no-untyped-def]
            return _album_with_tracks([first, second])

    class _Permissions:
        async def load(self, user_id, role):  # type: ignore[no-untyped-def]
            return EffectivePermissions(permissions=frozenset({Permission.PLAYBACK_USE}), version=1)

    app = FastAPI()
    app.include_router(
        catalog_module.build_catalog_router(
            _Store(), _Permissions(), _Engine(), artwork=_serving(refs)  # type: ignore[arg-type]
        )
    )
    async with _http(app) as client:
        body = (await client.get(f"/api/v1/albums/{_ALBUM_ID}")).json()

    _assert_signed_for_request(body["artwork"], album_ref)
    rows = [item["track"] for item in body["items"]]
    _assert_signed_for_request(rows[0]["artwork"], track_ref)
    _assert_signed_for_request(rows[0]["album"]["artwork"], album_ref)
    assert rows[1]["artwork"] is None  # la cadena de la pista no dio nada
    _assert_signed_for_request(rows[1]["album"]["artwork"], album_ref)
    # Una consulta por tipo; las pistas se resuelven contra **este** álbum (compilaciones).
    assert refs.track_calls == [([first, second], _ALBUM_ID)]
    assert refs.album_calls == [[_ALBUM_ID]] and refs.artist_calls == []
    assert len(refs.touched) == 1
    assert set(refs.touched[0]) == {album_ref.artwork_id, track_ref.artwork_id}


async def test_catalog_without_serving_keeps_null(monkeypatch: pytest.MonkeyPatch) -> None:
    only = ArtistSummary(id=uuid.uuid4(), name="X", disambiguation=None)

    class _Store:
        async def list_artists(self, *, limit, cursor):  # type: ignore[no-untyped-def]
            return ArtistPage(items=(only,), next_cursor=None)

    app = FastAPI()
    app.include_router(
        catalog_module.build_catalog_router(_Store(), SimpleNamespace(), _Engine())  # type: ignore[arg-type]
    )
    async with _http(app) as client:
        body = (await client.get("/api/v1/artists")).json()
    assert body["items"][0]["artwork"] is None


# --- biblioteca ---------------------------------------------------------------


def _library_app(refs: _FakeRefs) -> FastAPI:
    app = FastAPI()
    app.include_router(
        library_module.build_library_router(
            _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
            SimpleNamespace(
                load=lambda user_id, role: _async(
                    EffectivePermissions(permissions=frozenset({Permission.PLAYBACK_USE}), version=1)
                )
            ),  # type: ignore[arg-type]
            artwork=_serving(refs),
        )
    )
    return app


async def _async(value):  # type: ignore[no-untyped-def]
    return value


async def test_library_liked_tracks_wires_track_artwork(monkeypatch: pytest.MonkeyPatch) -> None:
    with_art, without = uuid.uuid4(), uuid.uuid4()
    ref = _ref("album")
    refs = _FakeRefs(tracks={with_art: TrackArtworkRefs(track=ref, album=None)})
    liked = [
        LikedTrack(track_id=with_art, liked_at=_NOW),
        LikedTrack(track_id=without, liked_at=_NOW - timedelta(minutes=1)),
    ]

    @asynccontextmanager
    async def versioned(engine, *, user_id):  # type: ignore[no-untyped-def]
        yield object(), 1

    async def list_liked(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        return liked

    async def all_ids(connection, user_id):  # type: ignore[no-untyped-def]
        return [item.track_id for item in liked]

    async def metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        return {
            i: LocalTrackMetadata(
                track_id=i, title="P", duration_ms=1, variant={}, variant_key="v",
                album_id=None, album_title=None, artists=(),
                shared_availability=TrackAvailability.METADATA_ONLY,
            )
            for i in track_ids
        }

    async def projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        return {i: TrackProjection(availability=RowAvailability.NOT_AVAILABLE, audio=None) for i in track_ids}

    async def states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        return {i: TrackUserState(is_liked=True, added_at=_NOW, in_library=True) for i in track_ids}

    async def bulk(connection, *, user_id, source):  # type: ignore[no-untyped-def]
        return NO_BULK

    for name, fake in (
        ("versioned_read", versioned),
        ("list_liked_tracks", list_liked),
        ("list_all_liked_track_ids", all_ids),
        ("load_local_track_metadata", metadata),
        ("load_track_projections", projections),
        ("load_user_states", states),
        ("load_list_bulk_info", bulk),
    ):
        monkeypatch.setattr(library_module, name, fake)

    async with _http(_library_app(refs)) as client:
        items = (await client.get("/api/v1/me/library/tracks")).json()["items"]

    _assert_signed_for_request(items[0]["row"]["track"]["artwork"], ref)
    assert items[1]["row"]["track"]["artwork"] is None
    assert refs.track_calls == [([with_art, without], None)] and refs.total_queries() == 1
    assert refs.touched == [[ref.artwork_id]]


async def test_library_saved_albums_wires_album_artwork(monkeypatch: pytest.MonkeyPatch) -> None:
    with_art, without = uuid.uuid4(), uuid.uuid4()
    ref = _ref()
    refs = _FakeRefs(albums={with_art: ref})

    async def list_saved(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        return [SavedAlbum(album_id=with_art, saved_at=_NOW), SavedAlbum(album_id=without, saved_at=_NOW)]

    async def cards(connection, album_ids):  # type: ignore[no-untyped-def]
        return {
            i: AlbumWithPrimaryArtist(
                album=AlbumSummary(i, "T", None, "album", "standard", 1),
                artist_id=uuid.uuid4(),
                artist_name="N",
            )
            for i in album_ids
        }

    monkeypatch.setattr(library_module, "list_saved_albums", list_saved)
    monkeypatch.setattr(library_module, "load_albums_with_primary_artist", cards)
    async with _http(_library_app(refs)) as client:
        items = (await client.get("/api/v1/me/library/albums")).json()["items"]

    _assert_signed_for_request(items[0]["album"]["artwork"], ref)
    assert items[1]["album"]["artwork"] is None
    assert refs.album_calls == [[with_art, without]] and refs.total_queries() == 1
    assert refs.touched == [[ref.artwork_id]]


async def test_library_followed_artists_wires_artist_artwork(monkeypatch: pytest.MonkeyPatch) -> None:
    with_art, without = uuid.uuid4(), uuid.uuid4()
    ref = _ref()
    refs = _FakeRefs(artists={with_art: ref})

    async def list_followed(connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        return [
            FollowedArtist(artist_id=with_art, followed_at=_NOW, album_count=1),
            FollowedArtist(artist_id=without, followed_at=_NOW, album_count=1),
        ]

    async def summaries(connection, artist_ids):  # type: ignore[no-untyped-def]
        return {i: ArtistSummary(id=i, name="N", disambiguation=None) for i in artist_ids}

    monkeypatch.setattr(library_module, "list_followed_artists", list_followed)
    monkeypatch.setattr(library_module, "load_artist_summaries", summaries)
    async with _http(_library_app(refs)) as client:
        items = (await client.get("/api/v1/me/library/artists")).json()["items"]

    _assert_signed_for_request(items[0]["artist"]["artwork"], ref)
    assert items[1]["artist"]["artwork"] is None
    assert refs.artist_calls == [[with_art, without]] and refs.total_queries() == 1
    assert refs.touched == [[ref.artwork_id]]


# --- recently_played ----------------------------------------------------------


async def test_recently_played_wires_album_and_artist_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    album_id, artist_id, bare_album = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    album_ref, artist_ref = _ref(), _ref()
    refs = _FakeRefs(albums={album_id: album_ref}, artists={artist_id: artist_ref})

    def listen(minutes: int, kind: str, context_id: uuid.UUID) -> HistoryListen:
        return HistoryListen(
            listen_id=uuid.uuid4(),
            track_id=uuid.uuid4(),
            started_at=_NOW - timedelta(minutes=minutes),
            context_kind=kind,
            context_id=str(context_id),
            external_album_title=None,
        )

    listens = [listen(1, "album", album_id), listen(2, "artist", artist_id), listen(3, "album", bare_album)]

    async def history(connection, user_id, *, window_start_at, cursor, limit):  # type: ignore[no-untyped-def]
        return listens

    async def metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        return {}

    async def cards(connection, album_ids):  # type: ignore[no-untyped-def]
        return {
            i: AlbumWithPrimaryArtist(
                album=AlbumSummary(i, "T", None, "album", "standard", 1),
                artist_id=uuid.uuid4(),
                artist_name="N",
            )
            for i in album_ids
        }

    async def artists(connection, artist_ids):  # type: ignore[no-untyped-def]
        return {i: ArtistSummary(id=i, name="N", disambiguation=None) for i in artist_ids}

    async def playlists(connection, user_id, playlist_ids):  # type: ignore[no-untyped-def]
        return []

    monkeypatch.setattr(recent_module, "list_history", history)
    monkeypatch.setattr(recent_module, "load_local_track_metadata", metadata)
    monkeypatch.setattr(recent_module, "load_albums_with_primary_artist", cards)
    monkeypatch.setattr(recent_module, "load_visible_artist_summaries", artists)
    monkeypatch.setattr(recent_module, "list_playlists_by_ids", playlists)
    app = FastAPI()
    app.include_router(
        recent_module.build_recently_played_router(
            _Engine(), clock=lambda: _NOW, artwork=_serving(refs)  # type: ignore[arg-type]
        )
    )
    async with _http(app) as client:
        items = (await client.get("/api/v1/me/recently-played")).json()["items"]

    _assert_signed_for_request(items[0]["album"]["artwork"], album_ref)
    _assert_signed_for_request(items[1]["artist"]["artwork"], artist_ref)
    assert items[2]["album"]["artwork"] is None
    assert refs.album_calls == [[album_id, bare_album]] and refs.artist_calls == [[artist_id]]
    assert refs.track_calls == []
    assert len(refs.touched) == 1
    assert set(refs.touched[0]) == {album_ref.artwork_id, artist_ref.artwork_id}
