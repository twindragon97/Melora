"""`routes/listens.py` sin base: composición HTTP de `POST /me/listens`."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes import listens as module
from melora.playback.models import (
    ListenContext,
    ListenContextKind,
    ListenOutcome,
    ListenStatus,
    RejectionReason,
)
from melora.playback.rules import ListenWindow

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/listens"
_UNKNOWN_TRACK = uuid.uuid4()
_HIDDEN_TRACKS: set[uuid.UUID] = set()
_HIDDEN_ARTISTS: set[uuid.UUID] = set()
contexts: list[ListenContext] = []
readiness_calls: list[uuid.UUID] = []


class _Engine:
    def __init__(self) -> None:
        self.transactions = 0

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        self.transactions += 1
        yield object()


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    calls: list[tuple] = []
    contexts.clear()

    async def fake_visible(connection, user_id, track_id):  # type: ignore[no-untyped-def]
        return track_id not in _HIDDEN_TRACKS

    async def fake_context(connection, context):  # type: ignore[no-untyped-def]
        if context.artist_id in _HIDDEN_ARTISTS:
            return ListenContext(ListenContextKind.OTHER)
        return context

    async def fake_record(connection, user_id, listen, context):  # type: ignore[no-untyped-def]
        calls.append((user_id, listen.client_listen_id))
        contexts.append(context)
        if listen.track_id == _UNKNOWN_TRACK:
            return ListenOutcome(
                listen.client_listen_id, ListenStatus.REJECTED, RejectionReason.UNKNOWN_TRACK
            )
        return ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED)

    async def no_merge(connection, track_ids):  # type: ignore[no-untyped-def]
        return {track_id: track_id for track_id in track_ids}

    # La resolución del salto va contra la base: la cubre `test_merged_track_playback_routes.py`
    # (pistas) y `test_artist_listens_radio_merged_s10a3.py` (artistas).
    monkeypatch.setattr(module, "resolve_live_track_ids", no_merge)
    monkeypatch.setattr(module, "resolve_live_artist_ids", no_merge)
    monkeypatch.setattr(module, "is_track_visible_to_user", fake_visible)
    monkeypatch.setattr(module, "context_visible_to_user", fake_context)
    monkeypatch.setattr(module, "record_listen", fake_record)

    async def fake_readiness(connection, user_id):  # type: ignore[no-untyped-def]
        readiness_calls.append(user_id)

    # El adelanto de readiness va contra la base: lo cubre `tests/integration/test_listens_route.py`.
    readiness_calls.clear()
    monkeypatch.setattr(module, "bring_readiness_forward", fake_readiness)
    return calls


def _item(
    *,
    started_ago: timedelta = timedelta(minutes=10),
    played_ms: int = 95_000,
    track_id: uuid.UUID | None = None,
) -> dict:
    return {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(track_id or uuid.uuid4()),
        "started_at": (datetime.now(timezone.utc) - started_ago).isoformat(),
        "played_ms": played_ms,
        "duration_ms": 190_000,
        "context": {"kind": "search"},
    }


def _client(
    engine: _Engine | None = None,
    *,
    authenticated: bool = True,
    limit_per_minute: int = 30,
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        module.build_listens_router(
            engine or _Engine(),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=limit_per_minute),
            ListenWindow(),
        )
    )
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_lote_mixto_devuelve_un_resultado_por_item_en_orden(recorded: list[tuple]) -> None:
    items = [
        _item(),
        _item(played_ms=1_000),
        _item(started_ago=timedelta(hours=-1)),
        _item(track_id=_UNKNOWN_TRACK),
        _item(),
    ]
    engine = _Engine()
    async with _client(engine) as client:
        response = await client.post(_PATH, json={"items": items})
    assert response.status_code == 200
    results = response.json()["results"]
    assert [r["client_listen_id"] for r in results] == [i["client_listen_id"] for i in items]
    assert [(r["status"], r.get("reason")) for r in results] == [
        ("recorded", None),
        ("not_counted", None),
        ("rejected", "future"),
        ("rejected", "unknown_track"),
        ("recorded", None),
    ]
    # El `future` del medio no impidió guardar el siguiente, y todo fue una transacción.
    assert [call[1] for call in recorded] == [
        uuid.UUID(items[0]["client_listen_id"]),
        uuid.UUID(items[3]["client_listen_id"]),
        uuid.UUID(items[4]["client_listen_id"]),
    ]
    assert engine.transactions == 1


async def test_un_lote_de_varias_escuchas_grabadas_adelanta_la_evaluacion_una_sola_vez(
    recorded: list[tuple],
) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json={"items": [_item(), _item(), _item()]})
    assert response.status_code == 200
    assert len(recorded) == 3
    assert readiness_calls == [_USER_ID]


async def test_un_lote_sin_escuchas_grabadas_no_adelanta_la_evaluacion(
    recorded: list[tuple],
) -> None:
    items = [_item(played_ms=1_000), _item(track_id=_UNKNOWN_TRACK)]
    async with _client() as client:
        response = await client.post(_PATH, json={"items": items})
    assert response.status_code == 200
    assert [r["status"] for r in response.json()["results"]] == ["not_counted", "rejected"]
    assert readiness_calls == []


async def test_started_at_del_final_del_calendario_se_rechaza_y_el_resto_del_lote_se_guarda(
    recorded: list[tuple],
) -> None:
    far = {**_item(), "started_at": "9999-12-31T23:59:59Z"}
    items = [_item(), far, _item()]
    async with _client() as client:
        response = await client.post(_PATH, json={"items": items})
    assert response.status_code == 200
    assert [(r["status"], r.get("reason")) for r in response.json()["results"]] == [
        ("recorded", None),
        ("rejected", "future"),
        ("recorded", None),
    ]
    assert len(recorded) == 2


async def test_started_at_sin_zona_es_422_y_no_escribe(recorded: list[tuple]) -> None:
    naive = {**_item(), "started_at": "2026-10-16T12:00:00"}
    engine = _Engine()
    async with _client(engine) as client:
        response = await client.post(_PATH, json={"items": [_item(), naive]})
    assert response.status_code == 422
    assert recorded == []
    assert engine.transactions == 0


async def test_el_user_id_es_el_de_la_sesion_aunque_el_cuerpo_traiga_otro(
    recorded: list[tuple],
) -> None:
    async with _client() as client:
        response = await client.post(
            _PATH, json={"items": [_item()], "user_id": str(uuid.uuid4())}
        )
    assert response.status_code == 422
    assert recorded == []
    async with _client() as client:
        await client.post(_PATH, json={"items": [_item()]})
    assert [call[0] for call in recorded] == [_USER_ID]


@pytest.mark.parametrize("count", [0, 51])
async def test_lote_fuera_de_1_a_50_es_422_y_no_escribe(
    recorded: list[tuple], count: int
) -> None:
    engine = _Engine()
    async with _client(engine) as client:
        response = await client.post(_PATH, json={"items": [_item() for _ in range(count)]})
    assert response.status_code == 422
    assert recorded == []
    assert engine.transactions == 0


async def test_lote_de_50_es_valido(recorded: list[tuple]) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json={"items": [_item() for _ in range(50)]})
    assert response.status_code == 200
    assert len(response.json()["results"]) == 50


async def test_sin_sesion_es_401_y_no_toca_nada(recorded: list[tuple]) -> None:
    async with _client(authenticated=False) as client:
        response = await client.post(_PATH, json={"items": [_item()]})
    assert response.status_code == 401
    assert recorded == []


async def test_la_peticion_31_en_un_minuto_es_429_con_retry_after(
    recorded: list[tuple],
) -> None:
    async with _client(limit_per_minute=30) as client:
        statuses = [
            (await client.post(_PATH, json={"items": [_item()]})).status_code
            for _ in range(30)
        ]
        assert set(statuses) == {200}
        response = await client.post(_PATH, json={"items": [_item()]})
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    assert len(recorded) == 30


async def test_pista_oculta_es_unknown_track_y_no_se_guarda(recorded: list[tuple]) -> None:
    hidden_track = uuid.uuid4()
    _HIDDEN_TRACKS.add(hidden_track)
    try:
        async with _client() as client:
            response = await client.post(_PATH, json={"items": [_item(track_id=hidden_track)]})
    finally:
        _HIDDEN_TRACKS.discard(hidden_track)
    assert response.json()["results"][0]["status"] == "rejected"
    assert response.json()["results"][0]["reason"] == "unknown_track"
    assert recorded == []


async def test_contexto_de_artista_oculto_pasa_a_other(recorded: list[tuple]) -> None:
    hidden_artist, visible_artist = uuid.uuid4(), uuid.uuid4()
    _HIDDEN_ARTISTS.add(hidden_artist)
    try:
        hidden = {**_item(), "context": {"kind": "artist", "id": str(hidden_artist)}}
        visible = {**_item(), "context": {"kind": "artist", "id": str(visible_artist)}}
        async with _client() as client:
            response = await client.post(_PATH, json={"items": [hidden, visible]})
    finally:
        _HIDDEN_ARTISTS.discard(hidden_artist)
    assert [r["status"] for r in response.json()["results"]] == ["recorded", "recorded"]
    assert [(c.kind, c.artist_id) for c in contexts] == [
        (ListenContextKind.OTHER, None),
        (ListenContextKind.ARTIST, visible_artist),
    ]


async def test_contexto_liked_songs_sin_id_se_guarda_y_con_id_es_invalid_context_por_item(
    recorded: list[tuple],
) -> None:
    liked, liked_with_id = _item(), _item()
    liked["context"] = {"kind": "liked_songs"}
    liked_with_id["context"] = {"kind": "liked_songs", "id": str(uuid.uuid4())}
    async with _client() as client:
        response = await client.post(_PATH, json={"items": [liked, liked_with_id, _item()]})
    # Un 200 con resultado por ítem: el ítem malo no tira el lote.
    assert response.status_code == 200
    assert [(r["status"], r.get("reason")) for r in response.json()["results"]] == [
        ("recorded", None),
        ("rejected", "invalid_context"),
        ("recorded", None),
    ]
    assert [context.kind for context in contexts] == [
        ListenContextKind.LIKED_SONGS,
        ListenContextKind.SEARCH,
    ]


async def test_contexto_external_album_se_guarda_y_lo_malo_es_invalid_context_por_item(
    recorded: list[tuple],
) -> None:
    def external(**context: object) -> dict:
        return {**_item(), "context": {"kind": "external_album", **context}}

    good = external(id="MPREb_abc123", title="  Un album ")
    bad_id = external(id="OLAK5uy_x", title="t")
    no_title = external(id="MPREb_abc123")
    empty_title = external(id="MPREb_abc123", title="  ")
    long_title = external(id="MPREb_abc123", title="t" * 501)
    async with _client() as client:
        response = await client.post(
            _PATH, json={"items": [good, bad_id, no_title, empty_title, long_title]}
        )
    assert response.status_code == 200
    assert [(r["status"], r.get("reason")) for r in response.json()["results"]] == [
        ("recorded", None),
        *[("rejected", "invalid_context")] * 4,
    ]
    assert [
        (c.kind, c.external_album_browse_id, c.external_album_title) for c in contexts
    ] == [(ListenContextKind.EXTERNAL_ALBUM, "MPREb_abc123", "Un album")]
