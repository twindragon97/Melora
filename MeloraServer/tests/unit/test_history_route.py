"""`routes/history.py` (M8 S4) sin base: composición HTTP, ventana, orden y cursor."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.catalog.availability import TrackAvailability
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.interfaces.http.local_track_search import TrackProjection
from melora.interfaces.http.routes import history as module
from melora.interfaces.http.track_row import RowAvailability
from melora.library.models import TrackUserState
from melora.playback import history_store
from melora.platform.pagination import decode_cursor
from melora.playback.history_store import HistoryListen

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/history"
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_TRACK_ID = uuid.uuid4()
_VERSION = 44


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


class _PermissionStore:
    async def load(self, user_id, role):  # type: ignore[no-untyped-def]
        return SimpleNamespace(permissions=frozenset({Permission.PLAYBACK_USE}))


def _listen(minutes_ago: int, *, listen_id: uuid.UUID | None = None) -> HistoryListen:
    return HistoryListen(
        listen_id=listen_id or uuid.uuid4(),
        track_id=_TRACK_ID,
        started_at=_NOW - timedelta(minutes=minutes_ago),
        context_kind="album",
        context_id=str(uuid.uuid4()),
    )


class _Store:
    """Imita el contrato de `list_history`: ventana, orden y cursor sobre una lista."""

    def __init__(self, listens: list[HistoryListen]) -> None:
        self.listens = listens
        self.user_ids: list[uuid.UUID] = []
        self.windows: list[datetime] = []
        # Quién tiene likeada `_TRACK_ID`, y las llamadas al cargador de estado.
        self.likers: set[uuid.UUID] = set()
        self.state_calls: list[tuple[uuid.UUID, list[uuid.UUID]]] = []

    async def list_history(self, connection, user_id, *, window_start_at, cursor, limit):  # type: ignore[no-untyped-def]
        self.user_ids.append(user_id)
        self.windows.append(window_start_at)
        rows = sorted(
            (item for item in self.listens if item.started_at >= window_start_at),
            key=lambda item: (item.started_at, item.listen_id),
            reverse=True,
        )
        if cursor is not None:
            after = decode_cursor(cursor)
            rows = [item for item in rows if (item.started_at, item.listen_id) < after]
        return rows[:limit]


@pytest.fixture(autouse=True)
def _versioned_read_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        async with engine.connect() as connection:
            yield connection, _VERSION

    monkeypatch.setattr(module, "versioned_read", fake_versioned_read)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store([])
    track = LocalTrackMetadata(
        track_id=_TRACK_ID,
        title="Pista",
        duration_ms=200_000,
        variant={},
        variant_key="v",
        album_id=None,
        album_title=None,
        artists=(),
        shared_availability=TrackAvailability.METADATA_ONLY,
    )

    async def fake_metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        return {track_id: track for track_id in track_ids if track_id == _TRACK_ID}

    async def fake_projections(connection, *, user_id, track_ids, progress_cache=None):  # type: ignore[no-untyped-def]
        return {
            track_id: TrackProjection(availability=RowAvailability.NOT_AVAILABLE, audio=None)
            for track_id in track_ids
        }

    async def fake_user_states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        fake.state_calls.append((user_id, list(track_ids)))
        liked = user_id in fake.likers
        return {
            track_id: TrackUserState(
                is_liked=liked, added_at=_NOW if liked else None, in_library=liked
            )
            for track_id in track_ids
        }

    monkeypatch.setattr(module, "load_user_states", fake_user_states)
    monkeypatch.setattr(module, "list_history", fake.list_history)
    monkeypatch.setattr(module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(module, "load_track_projections", fake_projections)
    return fake


def _client(*, authenticated: bool = True) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_history_router(
            _Engine(),  # type: ignore[arg-type]
            _PermissionStore(),  # type: ignore[arg-type]
            clock=lambda: _NOW,
        )
    )
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_sin_sesion_401(store: _Store) -> None:
    async with _client(authenticated=False) as client:
        response = await client.get(_PATH)
    assert response.status_code == 401
    assert store.user_ids == []


async def test_orden_mas_reciente_primero_y_usuario_de_la_sesion(store: _Store) -> None:
    older, newer = _listen(30), _listen(5)
    store.listens = [older, newer]
    async with _client() as client:
        response = await client.get(_PATH, params={"user_id": str(uuid.uuid4())})
    body = response.json()
    assert [item["listen_id"] for item in body["items"]] == [
        str(newer.listen_id),
        str(older.listen_id),
    ]
    assert body["next_cursor"] is None
    assert store.user_ids == [_USER_ID]


async def test_ventana_de_30_dias_mas_un_minuto_no_sale(store: _Store) -> None:
    inside = _listen(30 * 24 * 60 - 1)
    outside = _listen(30 * 24 * 60 + 1)
    store.listens = [inside, outside]
    async with _client() as client:
        response = await client.get(_PATH)
    assert [item["listen_id"] for item in response.json()["items"]] == [str(inside.listen_id)]
    assert store.windows == [_NOW - timedelta(days=30)]


async def test_cursor_malformado_422_sin_tocar_la_base(monkeypatch: pytest.MonkeyPatch) -> None:
    # Con el `list_history` real: el cursor se rechaza antes de ejecutar nada.
    async with _client() as client:
        for bad in ("no-es-base64!", "YWJj", "", "A" * 500):
            response = await client.get(_PATH, params={"cursor": bad})
            assert response.status_code == 422, bad
            assert response.json()["code"] == "validation_error"


@pytest.mark.parametrize("limit", ["0", "101", "-1", "abc"])
async def test_limit_fuera_de_rango_422(store: _Store, limit: str) -> None:
    async with _client() as client:
        response = await client.get(_PATH, params={"limit": limit})
    assert response.status_code == 422


async def test_paginacion_sin_solapes_ni_huecos(store: _Store) -> None:
    store.listens = [_listen(minutes) for minutes in range(1, 8)]
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    async with _client() as client:
        while True:
            params = {"limit": "3"} | ({"cursor": cursor} if cursor else {})
            body = (await client.get(_PATH, params=params)).json()
            pages += 1
            seen.extend(item["listen_id"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert pages == 3
    assert len(seen) == len(set(seen)) == 7
    expected = sorted(store.listens, key=lambda i: (i.started_at, i.listen_id), reverse=True)
    assert seen == [str(item.listen_id) for item in expected]


async def test_desempate_estable_con_el_mismo_started_at(store: _Store) -> None:
    same = [_listen(10, listen_id=uuid.UUID(int=n)) for n in (1, 2, 3)]
    store.listens = same
    async with _client() as client:
        first = (await client.get(_PATH, params={"limit": "2"})).json()
        second = (await client.get(_PATH, params={"limit": "2", "cursor": first["next_cursor"]})).json()
    ids = [i["listen_id"] for i in first["items"] + second["items"]]
    assert ids == [str(uuid.UUID(int=n)) for n in (3, 2, 1)]
    assert second["next_cursor"] is None


async def test_forma_de_la_entrada_y_de_row(store: _Store) -> None:
    entry = _listen(5)
    store.listens = [entry]
    async with _client() as client:
        body = (await client.get(_PATH)).json()
    item = body["items"][0]
    assert list(item) == ["listen_id", "played_at", "context", "row"]
    assert item["played_at"].endswith("Z")
    assert datetime.fromisoformat(item["played_at"]) == entry.started_at
    assert item["context"] == {"kind": "album", "id": entry.context_id}
    row = item["row"]
    assert row["item_id"] == str(entry.listen_id)
    assert row["position"] == 1
    assert row["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}
    assert row["availability"] == "not_available"
    assert row["track"]["id"] == str(_TRACK_ID)
    assert row["audio"] is None
    assert isinstance(row["available_actions"], list)


async def test_misma_pista_escuchada_dos_veces_sale_dos_veces(store: _Store) -> None:
    store.listens = [_listen(5), _listen(10)]
    async with _client() as client:
        items = (await client.get(_PATH)).json()["items"]
    assert [i["row"]["position"] for i in items] == [1, 2]
    assert items[0]["row"]["track"]["id"] == items[1]["row"]["track"]["id"]


async def test_la_fila_lleva_el_estado_del_solicitante_y_no_el_de_otro(store: _Store) -> None:
    store.listens = [_listen(5)]
    store.likers = {_USER_ID}
    async with _client() as client:
        mine = (await client.get(_PATH)).json()["items"][0]["row"]["user_state"]
    store.likers = {uuid.uuid4()}
    async with _client() as client:
        theirs = (await client.get(_PATH)).json()["items"][0]["row"]["user_state"]
    assert mine["is_liked"] is True
    assert mine["in_library"] is True
    assert mine["added_at"].endswith("Z")
    assert theirs == {"is_liked": False, "in_library": False, "added_at": None}


async def test_el_estado_se_carga_una_vez_por_pagina_con_las_pistas_sin_repetir(
    store: _Store,
) -> None:
    store.listens = [_listen(5), _listen(10), _listen(15)]
    async with _client() as client:
        response = await client.get(_PATH)
    assert len(response.json()["items"]) == 3
    assert store.state_calls == [(_USER_ID, [_TRACK_ID])]


async def test_pagina_vacia_no_pide_estado_de_filas_inexistentes(store: _Store) -> None:
    async with _client() as client:
        response = await client.get(_PATH)
    assert response.json()["items"] == []
    assert all(track_ids == [] for _, track_ids in store.state_calls)


def test_ventana_es_exactamente_30_dias() -> None:
    assert history_store.window_start(_NOW) == _NOW - timedelta(days=30)


def test_context_id_de_liked_songs_es_none() -> None:
    from types import SimpleNamespace

    from melora.playback.history_store import _context_id

    row = SimpleNamespace(
        context_playlist_id=None,
        context_album_id=None,
        context_artist_id=None,
        context_genre=None,
        context_external_album_browse_id=None,
    )
    assert _context_id(row) is None  # type: ignore[arg-type]


def test_context_id_de_external_album_es_su_browse_id() -> None:
    from types import SimpleNamespace

    from melora.playback.history_store import _context_id

    row = SimpleNamespace(
        context_playlist_id=None,
        context_album_id=None,
        context_artist_id=None,
        context_genre=None,
        context_external_album_browse_id="MPREb_abc",
    )
    assert _context_id(row) == "MPREb_abc"  # type: ignore[arg-type]


# --- M19 S3c: `version` en la raíz ----------------------------------------------


def _keys_below_root(node: object) -> list[str]:
    if isinstance(node, dict):
        return [*node, *(key for value in node.values() for key in _keys_below_root(value))]
    if isinstance(node, list):
        return [key for value in node for key in _keys_below_root(value)]
    return []


async def test_el_historial_lleva_version_solo_en_la_raiz(store: _Store) -> None:
    store.listens = [_listen(5)]
    async with _client() as client:
        body = (await client.get(_PATH)).json()

    assert body["version"] == _VERSION
    assert body["items"], "la prueba necesita al menos una fila"
    # El cliente instalado lee `items` y `next_cursor`; nada dentro lleva `version`.
    assert "version" not in _keys_below_root(body["items"])


async def test_version_y_proyecciones_en_la_misma_transaccion_y_metadatos_fuera(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.listens = [_listen(5)]
    events: list[str] = []
    versioned_connection = object()
    seen: dict[str, object] = {}

    @asynccontextmanager
    async def tracing_versioned_read(engine, *, user_id):  # type: ignore[no-untyped-def]
        events.append("versioned-open")
        yield versioned_connection, _VERSION
        events.append("versioned-close")

    original_projections = module.load_track_projections
    original_metadata = module.load_local_track_metadata
    original_list = module.list_history
    original_states = module.load_user_states

    async def spy_list(connection, *args, **kwargs):  # type: ignore[no-untyped-def]
        seen["listen"] = connection
        return await original_list(connection, *args, **kwargs)

    async def spy_projections(connection, **kwargs):  # type: ignore[no-untyped-def]
        seen["projections"] = connection
        return await original_projections(connection, **kwargs)

    async def spy_states(connection, user_id, track_ids):  # type: ignore[no-untyped-def]
        seen["states"] = connection
        return await original_states(connection, user_id, track_ids)

    async def spy_metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        events.append("metadata")
        seen["metadata"] = connection
        return await original_metadata(connection, track_ids)

    monkeypatch.setattr(module, "versioned_read", tracing_versioned_read)
    monkeypatch.setattr(module, "list_history", spy_list)
    monkeypatch.setattr(module, "load_track_projections", spy_projections)
    monkeypatch.setattr(module, "load_user_states", spy_states)
    monkeypatch.setattr(module, "load_local_track_metadata", spy_metadata)

    async with _client() as client:
        response = await client.get(_PATH)

    assert response.status_code == 200
    assert events == ["versioned-open", "versioned-close", "metadata"]
    assert all(seen[key] is versioned_connection for key in ("listen", "projections", "states"))
    assert seen["metadata"] is not versioned_connection
