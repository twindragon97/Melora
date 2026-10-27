"""`routes/recently_played.py` (M8 S5) sin base: derivación de contextos."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import recently_played as module
from melora.library.models import PlaylistSummary
from melora.playback.history_store import HistoryListen

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/recently-played"
_NOW = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
_ALBUM_A, _ALBUM_B, _ALBUM_C = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
_ARTIST = uuid.uuid4()


class _Engine:
    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield object()


def _listen(
    minutes_ago: int,
    *,
    kind: str = "album",
    context_id: uuid.UUID | str | None = None,
    track_id: uuid.UUID | None = None,
    title: str | None = None,
) -> HistoryListen:
    return HistoryListen(
        listen_id=uuid.uuid4(),
        track_id=track_id or uuid.uuid4(),
        started_at=_NOW - timedelta(minutes=minutes_ago),
        context_kind=kind,
        context_id=None if context_id is None else str(context_id),
        external_album_title=title,
    )


class _World:
    def __init__(self) -> None:
        self.listens: list[HistoryListen] = []
        self.album_of_track: dict[uuid.UUID, uuid.UUID | None] = {}
        self.calls: list[dict] = []  # type: ignore[type-arg]
        self.playlists: dict[uuid.UUID, str] = {}  # vivas y del usuario: id -> nombre actual
        self.liked_count = 0
        self.liked_count_users: list[uuid.UUID] = []
        self.metadata_requests: list[list[uuid.UUID]] = []
        self.copies: dict[str, module.CopyCard] = {}  # browse_id -> copia en el catalogo
        self.legacy_lookups: list[list[str]] = []
        self.artwork_album_ids: list[list[uuid.UUID]] = []
        self.copy_browse_id_of_album: dict[uuid.UUID, str] = {}  # album copia -> browse_id


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    state = _World()

    async def fake_list(connection, user_id, *, window_start_at, cursor, limit):  # type: ignore[no-untyped-def]
        state.calls.append({"user_id": user_id, "window": window_start_at, "limit": limit})
        return sorted(state.listens, key=lambda item: item.started_at, reverse=True)

    async def fake_metadata(connection, track_ids):  # type: ignore[no-untyped-def]
        state.metadata_requests.append(list(track_ids))
        return {
            track_id: SimpleNamespace(album_id=state.album_of_track.get(track_id))
            for track_id in track_ids
        }

    async def fake_albums(connection, ids, *, artwork=None):  # type: ignore[no-untyped-def]
        return {
            album_id: {"id": str(album_id), "title": "T", "artist": {"id": "x", "name": "N"}}
            for album_id in ids
            if album_id != _ALBUM_C  # _ALBUM_C: ya no existe
        }

    async def fake_artists(connection, ids, *, artwork=None):  # type: ignore[no-untyped-def]
        return {artist_id: {"id": str(artist_id), "name": "Ar"} for artist_id in ids}

    async def fake_playlists(connection, user_id, playlist_ids):  # type: ignore[no-untyped-def]
        now = datetime(2026, 1, 1, tzinfo=UTC)
        return [
            PlaylistSummary(
                id=playlist_id,
                name=name,
                description=None,
                track_count=0,
                created_at=now,
                updated_at=now,
                revision=1,
            )
            for playlist_id, name in state.playlists.items()
            if playlist_id in playlist_ids
        ]

    async def fake_count_liked(connection, user_id):  # type: ignore[no-untyped-def]
        state.liked_count_users.append(user_id)
        return state.liked_count

    async def fake_copies(connection, browse_ids):  # type: ignore[no-untyped-def]
        return {b: state.copies[b] for b in browse_ids if b in state.copies}

    async def fake_saved_artwork(connection, user_id, browse_ids):  # type: ignore[no-untyped-def]
        state.legacy_lookups.append(list(browse_ids))
        return {}

    async def fake_browse_ids(connection, album_ids):  # type: ignore[no-untyped-def]
        return {a: state.copy_browse_id_of_album[a] for a in album_ids if a in state.copy_browse_id_of_album}

    monkeypatch.setattr(module, "list_history", fake_list)
    monkeypatch.setattr(module, "browse_ids_by_album_id", fake_browse_ids)
    monkeypatch.setattr(module, "saved_artwork_by_browse_id", fake_saved_artwork)
    monkeypatch.setattr(module, "copy_cards_by_browse_id", fake_copies)
    monkeypatch.setattr(module, "count_liked_tracks", fake_count_liked)
    monkeypatch.setattr(module, "load_local_track_metadata", fake_metadata)
    monkeypatch.setattr(module, "load_album_bodies", fake_albums)
    monkeypatch.setattr(module, "load_artist_bodies", fake_artists)
    monkeypatch.setattr(module, "list_playlists_by_ids", fake_playlists)
    return state


def _client(*, authenticated: bool = True) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(module.build_recently_played_router(_Engine(), clock=lambda: _NOW))  # type: ignore[arg-type]
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _get(**params: str) -> httpx.Response:
    async with _client() as client:
        return await client.get(_PATH, params=params)


async def test_sin_sesion_401(world: _World) -> None:
    async with _client(authenticated=False) as client:
        response = await client.get(_PATH)
    assert response.status_code == 401
    assert world.calls == []


async def test_search_cae_al_album_de_la_pista(world: _World) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.listens = [_listen(5, kind="search", track_id=track)]
    body = (await _get()).json()
    assert [item["kind"] for item in body["items"]] == ["album"]
    assert body["items"][0]["album"]["id"] == str(_ALBUM_A)


@pytest.mark.parametrize("kind", ["search", "genre", "other"])
async def test_pista_sin_album_se_salta(world: _World, kind: str) -> None:
    world.listens = [_listen(5, kind=kind)]
    assert (await _get()).json() == {"items": []}


async def test_contexto_album_borrado_no_cae_al_album_de_la_pista(world: _World) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.listens = [_listen(5, kind="album", context_id=None, track_id=track)]
    assert (await _get()).json() == {"items": []}


async def test_album_que_ya_no_existe_se_salta(world: _World) -> None:
    world.listens = [_listen(5, context_id=_ALBUM_C), _listen(9, context_id=_ALBUM_A)]
    items = (await _get()).json()["items"]
    assert [item["album"]["id"] for item in items] == [str(_ALBUM_A)]


async def test_dos_escuchas_del_mismo_album_dan_un_elemento_con_la_mas_reciente(
    world: _World,
) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.listens = [
        _listen(30, context_id=_ALBUM_A),
        _listen(5, kind="search", track_id=track),
    ]
    items = (await _get()).json()["items"]
    assert len(items) == 1
    assert items[0]["last_played_at"] == "2026-10-16T11:55:00.000000Z"


async def test_orden_por_la_mas_reciente_y_artista_distinto_del_album(world: _World) -> None:
    world.listens = [
        _listen(50, context_id=_ALBUM_B),
        _listen(10, kind="artist", context_id=_ARTIST),
        _listen(20, context_id=_ALBUM_A),
    ]
    items = (await _get()).json()["items"]
    assert [item["kind"] for item in items] == ["artist", "album", "album"]
    assert items[0]["artist"]["id"] == str(_ARTIST)
    assert [item["album"]["id"] for item in items[1:]] == [str(_ALBUM_A), str(_ALBUM_B)]
    assert set(items[0]) == {"kind", "artist", "last_played_at"}


async def test_tope_por_limit_y_limit_fuera_de_rango_422(world: _World) -> None:
    world.listens = [_listen(minutes, context_id=uuid.uuid4()) for minutes in range(1, 31)]
    assert len((await _get()).json()["items"]) == 10
    assert len((await _get(limit="3")).json()["items"]) == 3
    assert len((await _get(limit="20")).json()["items"]) == 20
    for bad in ("0", "21", "x"):
        assert (await _get(limit=bad)).status_code == 422


async def test_usa_el_usuario_la_ventana_y_el_recorrido_acotado(world: _World) -> None:
    await _get()
    assert world.calls == [
        {"user_id": _USER_ID, "window": _NOW - timedelta(days=30), "limit": module.SCAN_LIMIT}
    ]
    assert module.SCAN_LIMIT == 500


async def test_artista_que_dejo_de_ser_visible_no_sale_en_el_estante(
    monkeypatch: pytest.MonkeyPatch, world: _World
) -> None:
    hidden = uuid.uuid4()

    async def only_visible(connection, ids):  # type: ignore[no-untyped-def]
        from melora.catalog.queries import ArtistSummary

        return {i: ArtistSummary(id=i, name="Ar", disambiguation=None) for i in ids if i != hidden}

    monkeypatch.undo()  # el fixture sustituía `load_artist_bodies`; aquí va el real
    monkeypatch.setattr(module, "list_history", lambda *a, **k: _async(world.listens))
    monkeypatch.setattr(module, "load_local_track_metadata", lambda *a, **k: _async({}))
    monkeypatch.setattr(module, "load_visible_artist_summaries", only_visible)
    world.listens = [
        _listen(5, kind="artist", context_id=hidden),
        _listen(9, kind="artist", context_id=_ARTIST),
    ]
    items = (await _get()).json()["items"]
    assert [item["artist"]["id"] for item in items] == [str(_ARTIST)]


async def _async(value):  # type: ignore[no-untyped-def]
    return value


async def test_contexto_playlist_viva_sale_con_su_nombre_actual(world: _World) -> None:
    playlist_id = uuid.uuid4()
    world.playlists[playlist_id] = "Nombre nuevo"
    world.listens = [_listen(5, kind="playlist", context_id=playlist_id)]
    item = (await _get()).json()["items"][0]
    assert item["kind"] == "playlist"
    assert item["playlist"]["id"] == str(playlist_id)
    assert item["playlist"]["name"] == "Nombre nuevo"
    assert "last_played_at" in item


async def test_playlist_borrada_o_ajena_se_salta_sin_caer_al_album_de_la_pista(
    world: _World,
) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    # `world.playlists` no la contiene: borrada o de otro usuario.
    world.listens = [
        _listen(5, kind="playlist", context_id=uuid.uuid4(), track_id=track),
        _listen(6, kind="playlist", context_id=None, track_id=track),
    ]
    assert (await _get()).json() == {"items": []}


async def test_playlist_se_deduplica_por_kind_e_id_y_convive_con_album(world: _World) -> None:
    playlist_id = uuid.uuid4()
    world.playlists[playlist_id] = "P"
    world.listens = [
        _listen(1, kind="playlist", context_id=playlist_id),
        _listen(2, kind="album", context_id=_ALBUM_A),
        _listen(3, kind="playlist", context_id=playlist_id),
    ]
    items = (await _get()).json()["items"]
    assert [item["kind"] for item in items] == ["playlist", "album"]


async def test_liked_songs_sale_como_tarjeta_propia_y_no_como_el_album_de_la_pista(
    world: _World,
) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.liked_count = 12
    world.listens = [_listen(5, kind="liked_songs", track_id=track)]
    body = (await _get()).json()
    assert body == {
        "items": [
            {
                "kind": "liked_songs",
                "liked_songs": {"track_count": 12},
                "last_played_at": "2026-10-16T11:55:00.000000Z",
            }
        ]
    }
    # Liked no necesita la pista para saber qué tarjeta es.
    assert world.metadata_requests == [[]]


async def test_dos_escuchas_de_liked_dan_una_tarjeta_con_la_mas_reciente_y_el_orden_se_mantiene(
    world: _World,
) -> None:
    playlist_id = uuid.uuid4()
    world.playlists[playlist_id] = "P"
    world.liked_count = 3
    world.listens = [
        _listen(1, kind="playlist", context_id=playlist_id),
        _listen(2, kind="liked_songs"),
        _listen(3, kind="album", context_id=_ALBUM_A),
        _listen(4, kind="liked_songs"),
    ]
    items = (await _get()).json()["items"]
    assert [item["kind"] for item in items] == ["playlist", "liked_songs", "album"]
    assert items[1]["last_played_at"] == "2026-10-16T11:58:00.000000Z"


async def test_liked_con_cero_likes_sale_igual_y_cuenta_del_usuario_de_la_sesion(
    world: _World,
) -> None:
    world.liked_count = 0
    world.listens = [_listen(5, kind="liked_songs")]
    items = (await _get()).json()["items"]
    assert [(item["kind"], item["liked_songs"]) for item in items] == [
        ("liked_songs", {"track_count": 0})
    ]
    assert world.liked_count_users == [_USER_ID]


async def test_sin_escuchas_de_liked_no_se_cuenta_nada(world: _World) -> None:
    world.listens = [_listen(5, kind="album", context_id=_ALBUM_A)]
    await _get()
    assert world.liked_count_users == []


async def test_liked_entra_en_el_tope_por_limit(world: _World) -> None:
    world.listens = [
        _listen(1, kind="liked_songs"),
        _listen(2, kind="album", context_id=_ALBUM_A),
    ]
    items = (await _get(limit="1")).json()["items"]
    assert [item["kind"] for item in items] == ["liked_songs"]


async def test_external_album_sale_con_browse_id_y_titulo_sin_tocar_el_catalogo(
    world: _World,
) -> None:
    track = uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.listens = [_listen(5, kind="external_album", context_id="MPREb_abc", title="Un album", track_id=track)]
    body = (await _get()).json()
    assert body == {
        "items": [
            {
                "kind": "external_album",
                "external_album": {"browse_id": "MPREb_abc", "title": "Un album", "artwork": None},
                "last_played_at": "2026-10-16T11:55:00.000000Z",
            }
        ]
    }
    # No cae al album de la pista ni necesita su metadato.
    assert world.metadata_requests == [[]]


async def test_external_album_se_agrupa_por_browse_id_con_el_titulo_de_la_ultima_escucha(
    world: _World,
) -> None:
    world.listens = [
        _listen(1, kind="external_album", context_id="MPREb_a", title="Nuevo"),
        _listen(2, kind="external_album", context_id="MPREb_b", title="Otro"),
        _listen(3, kind="external_album", context_id="MPREb_a", title="Viejo"),
    ]
    items = (await _get()).json()["items"]
    assert [item["external_album"] for item in items] == [
        {"browse_id": "MPREb_a", "title": "Nuevo", "artwork": None},
        {"browse_id": "MPREb_b", "title": "Otro", "artwork": None},
    ]
    assert items[0]["last_played_at"] == "2026-10-16T11:59:00.000000Z"


async def test_external_album_con_copia_toma_el_titulo_del_catalogo_y_no_lee_la_fila_vieja(
    world: _World,
) -> None:
    album_id = uuid.uuid4()
    world.copies["MPREb_copia"] = module.CopyCard(album_id, "Titulo del catalogo")
    world.listens = [
        _listen(1, kind="external_album", context_id="MPREb_copia", title="Titulo de la escucha"),
        _listen(2, kind="external_album", context_id="MPREb_vieja", title="Fila vieja"),
    ]
    items = (await _get()).json()["items"]
    # La forma de la tarjeta no cambia: `kind`, `browse_id`, `title`, `artwork`.
    assert items[0]["kind"] == "external_album"
    assert items[0]["external_album"] == {
        "browse_id": "MPREb_copia",
        "title": "Titulo del catalogo",
        "artwork": None,
    }
    # Sin copia: el titulo de la escucha, como siempre.
    assert items[1]["external_album"]["title"] == "Fila vieja"
    # La fila vieja del usuario solo se consulta por lo que no tiene copia.
    assert world.legacy_lookups == [["MPREb_vieja"]]


async def test_external_album_con_copia_no_toca_saved_external_album(world: _World) -> None:
    world.copies["MPREb_copia"] = module.CopyCard(uuid.uuid4(), "Copia")
    world.listens = [_listen(1, kind="external_album", context_id="MPREb_copia", title="x")]
    await _get()
    assert world.legacy_lookups == [[]]


async def test_escucha_sin_contexto_de_pista_en_una_copia_sale_como_external_album(
    world: _World,
) -> None:
    track, copy_album = uuid.uuid4(), uuid.uuid4()
    world.album_of_track[track] = copy_album
    world.copy_browse_id_of_album[copy_album] = "MPREb_copia"
    world.copies["MPREb_copia"] = module.CopyCard(copy_album, "Power Train")
    world.listens = [_listen(5, kind="search", track_id=track)]
    items = (await _get()).json()["items"]
    assert items == [
        {
            "kind": "external_album",
            "external_album": {"browse_id": "MPREb_copia", "title": "Power Train", "artwork": None},
            "last_played_at": "2026-10-16T11:55:00.000000Z",
        }
    ]


async def test_escucha_por_la_copia_y_explicita_del_mismo_browse_id_dan_una_tarjeta_la_mas_reciente(
    world: _World,
) -> None:
    track, copy_album = uuid.uuid4(), uuid.uuid4()
    world.album_of_track[track] = copy_album
    world.copy_browse_id_of_album[copy_album] = "MPREb_copia"
    world.copies["MPREb_copia"] = module.CopyCard(copy_album, "Power Train")
    world.listens = [
        _listen(10, kind="external_album", context_id="MPREb_copia", title="x"),
        _listen(2, kind="other", track_id=track),
    ]
    items = (await _get()).json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "external_album"
    assert items[0]["external_album"]["browse_id"] == "MPREb_copia"
    assert items[0]["last_played_at"] == "2026-10-16T11:58:00.000000Z"


async def test_contexto_album_con_la_id_de_una_copia_sale_como_external_album(
    world: _World,
) -> None:
    copy_album = uuid.uuid4()
    world.copy_browse_id_of_album[copy_album] = "MPREb_copia"
    world.copies["MPREb_copia"] = module.CopyCard(copy_album, "Power Train")
    world.listens = [_listen(3, kind="album", context_id=copy_album)]
    items = (await _get()).json()["items"]
    assert [item["kind"] for item in items] == ["external_album"]
    assert items[0]["external_album"]["browse_id"] == "MPREb_copia"


async def test_album_que_no_es_copia_sigue_siendo_album(world: _World) -> None:
    track, copy_album = uuid.uuid4(), uuid.uuid4()
    world.album_of_track[track] = _ALBUM_A
    world.copy_browse_id_of_album[copy_album] = "MPREb_otra"  # otra copia: no afecta a _ALBUM_A
    world.listens = [_listen(4, kind="search", track_id=track)]
    items = (await _get()).json()["items"]
    assert [item["kind"] for item in items] == ["album"]
    assert items[0]["album"]["id"] == str(_ALBUM_A)
