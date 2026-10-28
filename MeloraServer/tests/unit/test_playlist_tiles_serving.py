"""Teselas de playlist en `ArtworkServing` y `playlist_summary_body` (M28 S2a, U-S2)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timezone

from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork
from melora.interfaces.http.routes.playlists import playlist_summary_body
from melora.library.models import PlaylistSummary
from melora.library.rules import MOSAIC_SCAN_LIMIT
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner
from tests.unit.test_artwork_route_wiring import _KEYRING, _NOW, _SESSION

_SUMMARY = PlaylistSummary(
    id=uuid.uuid4(),
    name="Gym",
    description=None,
    track_count=0,
    created_at=datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc),
    updated_at=datetime(2026, 10, 2, 9, 30, tzinfo=timezone.utc),
    revision=1,
)


def _ref(state: str = "pending", blurhash: str | None = None) -> ArtworkRef:
    return ArtworkRef(uuid.uuid4(), state, blurhash, "none")  # type: ignore[arg-type]


class _FakeRefs:
    def __init__(self, tiles: dict[uuid.UUID, list[ArtworkRef]], albums: dict[uuid.UUID, ArtworkRef]) -> None:
        self._tiles = tiles
        self._albums = albums
        self.tile_calls: list[tuple[uuid.UUID, Sequence[uuid.UUID], int]] = []

    async def resolve_playlist_tiles(self, user_id, playlist_ids, scan_limit):  # type: ignore[no-untyped-def]
        self.tile_calls.append((user_id, playlist_ids, scan_limit))
        return self._tiles

    async def resolve_for_albums(self, album_ids):  # type: ignore[no-untyped-def]
        return self._albums


class _RecordingWait:
    """Doble de la espera: guarda lo que recibe y devuelve lo que se le diga."""

    def __init__(self, arrived: dict[uuid.UUID, str]) -> None:
        self.arrived = arrived
        self.received: list[ArtworkRef | None] = []

    async def blurhashes_within_budget(self, session_id, refs):  # type: ignore[no-untyped-def]
        self.received = list(refs)
        return self.arrived


class _Interest:
    def __init__(self) -> None:
        self.registered: list[uuid.UUID] = []

    def register(self, session_id, artwork_ids) -> None:  # type: ignore[no-untyped-def]
        self.registered = list(artwork_ids)


def _serving(refs: _FakeRefs, wait: _RecordingWait | None = None, interest: _Interest | None = None) -> ArtworkServing:
    return ArtworkServing(
        refs, lambda: _KEYRING, clock=lambda: _NOW, wait=wait, interest=interest  # type: ignore[arg-type]
    )


class TestSummaryBody:
    def test_emits_artwork_tiles_even_when_empty_and_artwork_null(self) -> None:
        body = playlist_summary_body(_SUMMARY, [])

        assert body["artwork_tiles"] == []
        assert "artwork_tiles" in body
        assert body["artwork"] is None

    def test_emits_the_tiles_it_is_given(self) -> None:
        tiles: list[dict[str, object]] = [{"id": "x"}]

        assert playlist_summary_body(_SUMMARY, tiles)["artwork_tiles"] == tiles


class TestPlaylistTiles:
    def test_unknown_playlist_has_no_tiles(self) -> None:
        signer = ArtworkSigner(
            user_id=_SESSION.user_id, session_id=_SESSION.session_id, keyring=_KEYRING, now=_NOW
        )

        assert RequestArtwork(signer=signer).playlist_tiles_of(uuid.uuid4()) == []

    async def test_load_resolves_for_the_owner_and_serializes(self) -> None:
        playlist_id = uuid.uuid4()
        refs = _FakeRefs({playlist_id: [_ref("available", "LEHV6n")]}, {})

        artwork = await _serving(refs).load(_SESSION, playlist_ids=[playlist_id])

        assert refs.tile_calls == [(_SESSION.user_id, [playlist_id], MOSAIC_SCAN_LIMIT)]
        assert len(artwork.playlist_tiles_of(playlist_id)) == 1

    async def test_without_playlist_ids_nothing_is_queried(self) -> None:
        refs = _FakeRefs({}, {})

        await _serving(refs).load(_SESSION)

        assert refs.tile_calls == []

    async def test_pending_tiles_are_served_and_unsettled(self) -> None:
        playlist_id = uuid.uuid4()
        pending, settled = _ref("pending"), _ref("available", "LEHV6n")
        refs = _FakeRefs({playlist_id: [pending, settled]}, {})

        artwork = await _serving(refs).load(_SESSION, playlist_ids=[playlist_id])

        assert set(artwork.served_ids()) == {pending.artwork_id, settled.artwork_id}
        assert artwork.unsettled_ids() == [pending.artwork_id]

    async def test_tiles_never_reach_the_bounded_wait(self) -> None:
        playlist_id, album_id = uuid.uuid4(), uuid.uuid4()
        tile, album = _ref(), _ref()
        wait = _RecordingWait({})
        refs = _FakeRefs({playlist_id: [tile]}, {album_id: album})

        await _serving(refs, wait).load(_SESSION, playlist_ids=[playlist_id], album_ids=[album_id])

        assert wait.received == [album]

    async def test_tiles_survive_the_rebuild_when_a_blurhash_arrives_for_another_cover(self) -> None:
        playlist_id, album_id = uuid.uuid4(), uuid.uuid4()
        tile, album = _ref(), _ref()
        wait = _RecordingWait({album.artwork_id: "LEHV6n"})
        interest = _Interest()
        refs = _FakeRefs({playlist_id: [tile]}, {album_id: album})

        artwork = await _serving(refs, wait, interest).load(
            _SESSION, playlist_ids=[playlist_id], album_ids=[album_id]
        )

        assert artwork.albums[album_id].blurhash == "LEHV6n"  # type: ignore[union-attr]
        assert len(artwork.playlist_tiles_of(playlist_id)) == 1
        # El interés, tras la espera, incluye la tesela pending (el álbum sigue pending por estado).
        assert tile.artwork_id in interest.registered
