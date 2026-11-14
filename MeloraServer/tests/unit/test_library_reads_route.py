"""`routes/library.py` (M10 S6) sin base: Liked Songs y `contains`."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.models import BulkSourceKind
from melora.catalog.availability import TrackAvailability
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.list_bulk import NO_BULK, ListBulkInfo
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import library as module
from melora.interfaces.http.track_row import RowAvailability
from melora.library import like_store
from melora.library.like_store import LikedTrack
from melora.library.models import TrackUserState
from melora.platform.pagination import decode_cursor

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/library/tracks"
_CONTAINS = _PATH + "/contains"
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _PermissionStore:
    def __init__(self) -> None:
        self.loads = 0

    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        self.loads += 1
        return SimpleNamespace(permissions=frozenset({Permission.PLAYBACK_USE}))


def _liked(minutes_ago: int) -> LikedTrack:
    return LikedTrack(track_id=uuid.uuid4(), liked_at=_NOW - timedelta(minutes=minutes_ago))


class _Store:
    """Imita `list_liked_tracks`: orden `(liked_at, track_id)` descendente y cursor."""

    def __init__(self) -> None:
        self.likes: list[LikedTrack] = []
        self.known_tracks: set[uuid.UUID] | None = None
        self.user_ids: list[uuid.UUID] = []
        self.state_calls: list[list[uuid.UUID]] = []
        self.permissions = _PermissionStore()
        self.liked_bulk_info: ListBulkInfo = NO_BULK
        self.bulk_sources: list[tuple[uuid.UUID, tuple[BulkSourceKind, str]]] = []

    async def list_liked(self, connection, user_id, *, cursor, limit):  # type: ignore[no-untyped-def]
        self.user_ids.append(user_id)
        rows = sorted(self.likes, key=lambda item: (item.liked_at, item.track_id), reverse=True)
        if cursor is not None:
            after = decode_cursor(cursor)
            rows = [item for item in rows if (item.liked_at, item.track_id) < after]
        return rows[:limit]

    async def metadata(self, connection, track_ids):  # type: ignore[no-untyped-def]
        return {
            track_id: LocalTrackMetadata(
                track_id=track_id,
                title="Pista",
                duration_ms=200_000,
                variant={},
                variant_key="v",
                album_id=None,
                album_title=None,
                artists=(),
                shared_availability=TrackAvailability.METADATA_ONLY,
            )
            for track_id in track_ids
            if self.known_tracks is None or track_id in self.known_tracks
        }

    async def projections(self, connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        return {
            track_id: TrackProjection(availability=RowAvailability.NOT_AVAILABLE, audio=None)
            for track_id in track_ids
        }

    async def user_states(self, connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        self.state_calls.append(list(track_ids))
        by_track = {item.track_id: item for item in self.likes}
        return {
            track_id: TrackUserState(
                is_liked=track_id in by_track,
                added_at=by_track[track_id].liked_at if track_id in by_track else None,
                in_library=track_id in by_track,
            )
            for track_id in track_ids
        }

    async def all_ids(self, connection, user_id):  # type: ignore[no-untyped-def]
        return [item.track_id for item in self.likes]

    async def bulk_info(self, connection, *, user_id, source):  # type: ignore[no-untyped-def]
        self.bulk_sources.append((user_id, source))
        return self.liked_bulk_info

    async def among(self, connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        self.user_ids.append(user_id)
        liked = {item.track_id for item in self.likes}
        return frozenset(track_id for track_id in track_ids if track_id in liked)


@asynccontextmanager
async def _versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
    yield object(), 44


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(module, "versioned_read", _versioned_read)
    monkeypatch.setattr(module, "list_liked_tracks", fake.list_liked)
    monkeypatch.setattr(module, "load_local_track_metadata", fake.metadata)
    monkeypatch.setattr(module, "load_track_projections", fake.projections)
    monkeypatch.setattr(module, "load_user_states", fake.user_states)
    monkeypatch.setattr(module, "liked_among", fake.among)

    resolve_calls: list[list[uuid.UUID]] = []

    async def no_merge(connection, track_ids):  # type: ignore[no-untyped-def]
        resolve_calls.append(list(track_ids))
        return {track_id: track_id for track_id in track_ids}

    # La resolución del salto va contra la base: la cubre `test_merged_track_library_routes.py`.
    fake.resolve_calls = resolve_calls  # type: ignore[attr-defined]
    monkeypatch.setattr(module, "resolve_live_track_ids", no_merge)
    monkeypatch.setattr(module, "load_list_bulk_info", fake.bulk_info)
    monkeypatch.setattr(module, "list_all_liked_track_ids", fake.all_ids)
    return fake


def _client(store: _Store, *, authenticated: bool = True) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_library_router(
            _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(),
            store.permissions,  # type: ignore[arg-type]
        )
    )
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_sin_sesion_401(store: _Store) -> None:
    async with _client(store, authenticated=False) as client:
        assert (await client.get(_PATH)).status_code == 401
        assert (await client.get(_CONTAINS, params={"ids": str(uuid.uuid4())})).status_code == 401
    assert store.user_ids == []


async def test_sobre_de_liked_songs_item_id_y_fecha(store: _Store) -> None:
    older, newer = _liked(30), _liked(5)
    store.likes = [older, newer]
    async with _client(store) as client:
        response = await client.get(_PATH, params={"user_id": str(uuid.uuid4())})
    assert response.status_code == 200
    body = response.json()
    assert body["track_list"] == {
        "kind": "liked_songs",
        "id": None,
        "supports_bulk_download": True,
        "revision": None,
    }
    assert body["next_cursor"] is None
    assert [item["row"]["item_id"] for item in body["items"]] == [
        f"liked-{newer.track_id}",
        f"liked-{older.track_id}",
    ]
    assert [item["row"]["position"] for item in body["items"]] == [1, 2]
    assert body["items"][0]["added_at"] == "2026-10-16T11:55:00.000000Z"
    # El id de la fila no es el de la pista (ADR-0011 §10.1) y la identidad es la de la sesión.
    assert body["items"][0]["row"]["item_id"] != str(newer.track_id)
    assert store.user_ids == [_USER_ID]


async def test_la_fila_lleva_user_state_real_cargado_una_vez_por_pagina(store: _Store) -> None:
    store.likes = [_liked(minutes) for minutes in (1, 2, 3)]
    async with _client(store) as client:
        body = (await client.get(_PATH)).json()
    assert len(store.state_calls) == 1
    assert len(store.state_calls[0]) == 3
    for item in body["items"]:
        assert item["row"]["user_state"]["is_liked"] is True
        assert item["row"]["user_state"]["added_at"] == item["added_at"]


async def test_pagina_vacia_no_consulta_permisos(store: _Store) -> None:
    async with _client(store) as client:
        body = (await client.get(_PATH)).json()
    assert body["items"] == []
    assert body["next_cursor"] is None
    assert store.permissions.loads == 0


async def test_paginacion_con_cursor_de_ida_y_vuelta_sin_solapes_ni_huecos(store: _Store) -> None:
    same_moment = [_liked(10), _liked(10)]
    store.likes = [_liked(minutes) for minutes in range(1, 6)] + same_moment
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    async with _client(store) as client:
        while True:
            params = {"limit": "3"} | ({"cursor": cursor} if cursor else {})
            body = (await client.get(_PATH, params=params)).json()
            pages += 1
            seen.extend(item["row"]["item_id"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert pages == 3
    assert sorted(seen) == sorted(f"liked-{item.track_id}" for item in store.likes)
    assert len(set(seen)) == len(store.likes)


async def test_el_cursor_codifica_la_ultima_fila_de_la_pagina(store: _Store) -> None:
    store.likes = [_liked(minutes) for minutes in (1, 2, 3)]
    async with _client(store) as client:
        body = (await client.get(_PATH, params={"limit": "2"})).json()
    ordered = sorted(store.likes, key=lambda item: (item.liked_at, item.track_id), reverse=True)
    assert decode_cursor(body["next_cursor"]) == (ordered[1].liked_at, ordered[1].track_id)


async def test_limite_exacto_no_inventa_otra_pagina(store: _Store) -> None:
    store.likes = [_liked(minutes) for minutes in (1, 2)]
    async with _client(store) as client:
        body = (await client.get(_PATH, params={"limit": "2"})).json()
    assert len(body["items"]) == 2
    assert body["next_cursor"] is None


@pytest.mark.parametrize("limit", ["0", "201", "-1", "abc"])
async def test_limit_fuera_de_rango_422(store: _Store, limit: str) -> None:
    async with _client(store) as client:
        response = await client.get(_PATH, params={"limit": limit})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_limit_200_es_valido(store: _Store) -> None:
    async with _client(store) as client:
        assert (await client.get(_PATH, params={"limit": "200"})).status_code == 200


async def test_cursor_ilegible_422_con_el_store_real(monkeypatch: pytest.MonkeyPatch) -> None:
    # Con el `list_liked_tracks` real: el cursor se rechaza antes de ejecutar nada.
    store = _Store()
    monkeypatch.setattr(module, "list_liked_tracks", like_store.list_liked_tracks)
    async with _client(store) as client:
        for bad in ("no-es-base64!", "YWJj", "", "A" * 500):
            response = await client.get(_PATH, params={"cursor": bad})
            assert response.status_code == 422, bad
            assert response.json()["code"] == "validation_error"


async def test_una_pista_sin_metadatos_se_omite_pero_no_rompe_la_pagina(store: _Store) -> None:
    present, missing = _liked(1), _liked(2)
    store.likes = [present, missing]
    store.known_tracks = {present.track_id}
    async with _client(store) as client:
        body = (await client.get(_PATH)).json()
    assert [item["row"]["item_id"] for item in body["items"]] == [f"liked-{present.track_id}"]


async def test_contains_responde_por_cada_id_en_el_orden_pedido(store: _Store) -> None:
    liked, other = _liked(1), uuid.uuid4()
    store.likes = [liked]
    async with _client(store) as client:
        response = await client.get(_CONTAINS, params={"ids": f"{other},{liked.track_id}"})
    assert response.status_code == 200
    assert response.json() == {"liked": {str(other): False, str(liked.track_id): True}}
    assert list(response.json()["liked"]) == [str(other), str(liked.track_id)]
    assert store.user_ids == [_USER_ID]


async def test_contains_no_comprueba_visibilidad_ni_pide_permiso_de_escritura(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("contains no debe mirar la visibilidad")

    monkeypatch.setattr(module, "is_track_addable_by_user", explode)
    liked = _liked(1)
    store.likes = [liked]
    async with _client(store) as client:
        response = await client.get(_CONTAINS, params={"ids": str(liked.track_id)})
    assert response.json() == {"liked": {str(liked.track_id): True}}


def _ids(count: int) -> str:
    return ",".join(str(uuid.uuid4()) for _ in range(count))


async def test_contains_acepta_de_1_a_50_ids(store: _Store) -> None:
    async with _client(store) as client:
        assert (await client.get(_CONTAINS, params={"ids": _ids(1)})).status_code == 200
        response = await client.get(_CONTAINS, params={"ids": _ids(50)})
    assert response.status_code == 200
    assert len(response.json()["liked"]) == 50


async def test_contains_resuelve_el_salto_en_una_sola_llamada_con_todos_los_ids(
    store: _Store,
) -> None:
    """Sin N+1: una llamada por lote con la lista entera, no una por id."""
    async with _client(store) as client:
        response = await client.get(_CONTAINS, params={"ids": _ids(50)})
    assert response.status_code == 200
    calls = store.resolve_calls  # type: ignore[attr-defined]
    assert len(calls) == 1
    assert len(calls[0]) == 50


@pytest.mark.parametrize("make", [lambda: _ids(51), lambda: "", lambda: "no-es-uuid",
                                   lambda: _ids(2) + ",", lambda: ",,"])
async def test_contains_ids_invalidos_422(store: _Store, make) -> None:  # type: ignore[no-untyped-def]
    async with _client(store) as client:
        response = await client.get(_CONTAINS, params={"ids": make()})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert store.user_ids == []


async def test_contains_ids_repetidos_422(store: _Store) -> None:
    repeated = str(uuid.uuid4())
    async with _client(store) as client:
        response = await client.get(_CONTAINS, params={"ids": f"{repeated},{repeated}"})
    assert response.status_code == 422


async def test_contains_sin_ids_422(store: _Store) -> None:
    async with _client(store) as client:
        response = await client.get(_CONTAINS)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_liked_lleva_active_bulk_resumen_de_siete_claves_y_la_fuente_liked(
    store: _Store,
) -> None:
    first, second = _liked(30), _liked(5)
    store.likes = [first, second]
    store.liked_bulk_info = ListBulkInfo(
        {"id": "b-1", "state": "waiting_for_choices"}, frozenset({first.track_id}), frozenset()
    )
    async with _client(store) as client:
        body = (await client.get(_PATH)).json()

    assert body["active_bulk"] == {"id": "b-1", "state": "waiting_for_choices"}
    assert body["download_summary"] == {
        "total": 2,
        "available": 0,
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 1,
    }
    assert store.bulk_sources == [(_USER_ID, (BulkSourceKind.LIKED, "liked"))]


async def test_liked_sin_lote_lleva_active_bulk_nulo(store: _Store) -> None:
    store.likes = [_liked(5)]
    async with _client(store) as client:
        body = (await client.get(_PATH)).json()

    assert body["active_bulk"] is None
    assert body["download_summary"]["cancelled"] == 0


async def test_el_resumen_de_liked_cuenta_toda_la_lista_y_no_la_pagina(store: _Store) -> None:
    likes = [_liked(minutes) for minutes in range(1, 6)]
    store.likes = likes
    # El más antiguo queda fuera de la primera página de 2 y está cancelado.
    oldest = min(likes, key=lambda item: item.liked_at)
    store.liked_bulk_info = ListBulkInfo(None, frozenset({oldest.track_id}), frozenset())
    async with _client(store) as client:
        body = (await client.get(_PATH, params={"limit": 2})).json()

    assert len(body["items"]) == 2
    assert body["next_cursor"] is not None
    assert body["download_summary"]["total"] == 5
    assert body["download_summary"]["cancelled"] == 1
