"""`GET /api/v1/artists/{id}` lleva `on_your_server` (M10 v2 S4b), sin base ni red.

La sección es la misma que la de la página externa del artista: mismas filas
(`catalog_row`), mismo tope y misma forma. Las consultas SQL reales son
`test_catalog_routes.py` y `test_external_pages_route.py`.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import AlbumSummary, ArtistDetail
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http import catalog_rows as rows_module
from melora.interfaces.http.artist_on_server import ArtistOnServer
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.routes import catalog as catalog_module
from melora.interfaces.http.routes.catalog import build_catalog_router
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState

_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_ARTIST_ID = uuid.uuid4()
_MAPPED = uuid.uuid4()
_BARE = uuid.uuid4()
_HIDDEN = uuid.uuid4()
_ALBUM = AlbumSummary(
    id=uuid.uuid4(),
    title="Back in Black",
    release_date=None,
    release_type="album",
    edition="standard",
    total_tracks=10,
)


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _Store:
    async def get_artist_with_albums(self, artist_id: UUID) -> ArtistDetail:
        return ArtistDetail(id=artist_id, name="AC/DC", disambiguation=None, albums=(_ALBUM,))


class _PermissionStore:
    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(
            permissions=frozenset({Permission.DOWNLOADS_REQUEST, Permission.LIBRARY_MANAGE_OWN}),
            version=1,
        )


@pytest.fixture(autouse=True)
def database_doubles(monkeypatch: pytest.MonkeyPatch) -> list[list[UUID]]:
    loaded_for: list[list[UUID]] = []

    async def fake_followed(connection: object, user_id: UUID, artist_id: UUID) -> None:
        return None

    async def fake_browse_ids(connection: object, artist_ids: list[UUID]) -> dict[UUID, str]:
        return {}

    async def fake_on_server(connection, *, user_id, artist_ids):  # type: ignore[no-untyped-def]
        loaded_for.append(list(artist_ids))
        return ArtistOnServer(
            [_MAPPED, _BARE, _HIDDEN], [_ALBUM], 9, video_ids={_MAPPED: "mmmmmmmmmmm"}
        )

    async def fake_metadata(connection: object, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {
            t: LocalTrackMetadata(
                track_id=t,
                title="Thunderstruck",
                duration_ms=292_000,
                variant={},
                variant_key="vk",
                album_id=None,
                album_title=None,
                artists=(),
                shared_availability=TrackAvailability.AVAILABLE,
            )
            for t in track_ids
            if t != _HIDDEN
        }

    async def fake_projections(connection: object, *, user_id: UUID, track_ids: list[UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return {t: TrackProjection(RowAvailability.AVAILABLE, None) for t in track_ids}

    async def fake_states(connection: object, user_id: UUID, track_ids: list[UUID]):  # type: ignore[no-untyped-def]
        return {t: TrackUserState(is_liked=False, added_at=None, in_library=False) for t in track_ids}

    async def fake_live_artist(connection: object, artist_id: UUID) -> UUID:
        return artist_id

    monkeypatch.setattr(catalog_module, "resolve_live_artist_id", fake_live_artist)
    monkeypatch.setattr(catalog_module, "followed_at_of_identity", fake_followed)
    monkeypatch.setattr(catalog_module, "browse_ids_of_artists", fake_browse_ids)
    monkeypatch.setattr(catalog_module, "load_artist_on_server", fake_on_server)
    monkeypatch.setattr(rows_module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(rows_module, "load_track_projections", fake_projections)
    monkeypatch.setattr(rows_module, "load_user_states", fake_states)
    return loaded_for


def _client() -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_catalog_router(_Store(), _PermissionStore(), _Engine())  # type: ignore[arg-type]
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _section() -> dict[str, object]:
    async with _client() as client:
        response = await client.get(f"/api/v1/artists/{_ARTIST_ID}")
    assert response.status_code == 200
    return response.json()["on_your_server"]


async def test_la_ficha_lleva_filas_albumes_y_total_de_ese_artista(
    database_doubles: list[list[UUID]],
) -> None:
    section = await _section()

    assert database_doubles == [[_ARTIST_ID]]
    assert section["total_tracks"] == 9
    assert [t["item_id"] for t in section["tracks"]] == [  # type: ignore[attr-defined]
        "artist-on-server-1",
        "artist-on-server-2",
    ]
    assert section["albums"][0]["id"] == str(_ALBUM.id)  # type: ignore[index]


async def test_las_filas_son_las_del_catalogo_con_video_id_o_null() -> None:
    tracks = (await _section())["tracks"]

    assert [t["track_id"] for t in tracks] == [str(_MAPPED), str(_BARE)]  # type: ignore[attr-defined]
    assert [t["video_id"] for t in tracks] == ["mmmmmmmmmmm", None]  # type: ignore[attr-defined]
    assert tracks[0]["available_actions"]  # type: ignore[index]
    assert tracks[0]["user_state"]["is_liked"] is False  # type: ignore[index]
