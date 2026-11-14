"""M24d S4a-2: las cuatro rutas de reproduccion/playlist con el id de una pista **fusionada**.

La absorbida (A) queda con `merged_into_id` apuntando a la superviviente (B); el cliente instalado
sigue mandando A. La fusion se pone a mano: estas pruebas miden las rutas, no la funcion del merge.
B lleva un titulo propio para distinguir, en lo que llega a Last.fm, B de cualquier otra pista.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from melora.acquisition.store import resolve_live_track_ids
from melora.interfaces.http.routes import listens as listens_module
from tests.integration.test_listens_route import _item
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401
from tests.integration.test_now_playing_t import (  # noqa: F401
    Lastfm,
    _linked_user,
    _post,
    _visible_track,
    lastfm,
)

_LISTENS = "/api/v1/me/listens"
_PLAYLISTS = "/api/v1/me/playlists"
_SURVIVOR_TITLE = "Titulo-De-La-Superviviente"
_RESOLVER_SQL_PREFIXES = (
    "SELECT merged_into_id FROM track WHERE id",
    "SELECT id, merged_into_id FROM track WHERE id",
)


@dataclass
class _Pair:
    stack: Stack
    absorbed: uuid.UUID
    survivor: uuid.UUID
    plain: uuid.UUID


@pytest.fixture
async def pair(stack: Stack):
    survivor = await _visible_track(stack)
    plain = await _visible_track(stack)
    absorbed = await stack.world.track()
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :b WHERE id = :a"), {"a": absorbed, "b": survivor}
        )
        await connection.execute(
            text("UPDATE track SET title = :t WHERE id = :b"), {"t": _SURVIVOR_TITLE, "b": survivor}
        )
    yield _Pair(stack, absorbed, survivor, plain)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "DELETE FROM playlist_item WHERE playlist_id IN "
                "(SELECT id FROM playlist WHERE user_id = ANY(:u))"
            ),
            {"u": stack.world.user_ids},
        )
        await connection.execute(
            text("DELETE FROM playlist WHERE user_id = ANY(:u)"), {"u": stack.world.user_ids}
        )
        await connection.execute(text("UPDATE track SET merged_into_id = NULL WHERE id = :a"), {"a": absorbed})


async def _listen_tracks(stack: Stack, user_id: uuid.UUID) -> list[uuid.UUID]:
    async with stack.engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT track_id FROM listen WHERE user_id = :u ORDER BY started_at"), {"u": user_id}
        )
        return [row[0] for row in rows]


async def _playlist_tracks(stack: Stack, user_id: uuid.UUID) -> list[uuid.UUID]:
    async with stack.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT pi.track_id FROM playlist_item pi JOIN playlist p ON p.id = pi.playlist_id "
                "WHERE p.user_id = :u"
            ),
            {"u": user_id},
        )
        return [row[0] for row in rows]


# --- 1. now-playing -------------------------------------------------------------------------------


async def test_now_playing_con_id_viejo_llega_a_lastfm_con_los_datos_de_la_superviviente(
    pair: _Pair, lastfm: Lastfm
) -> None:
    _, header, session_key = await _linked_user(pair.stack)
    response = await _post(pair.stack, lastfm, header, pair.absorbed)
    assert response.status_code == 204
    [params] = lastfm.requests  # el 204 ya lo daba antes sin hacer nada: lo que importa es la llamada
    assert params["method"] == "track.updateNowPlaying" and params["sk"] == session_key
    assert params["track"] == _SURVIVOR_TITLE


# --- 2. escucha -----------------------------------------------------------------------------------


async def test_escucha_con_id_viejo_se_acepta_y_cuenta_para_la_superviviente(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    listen_id = uuid.uuid4()
    response = await pair.stack.client.post(
        _LISTENS, json={"items": [_item(pair.absorbed, client_listen_id=listen_id)]}, headers=header
    )
    assert response.status_code == 200
    [result] = response.json()["results"]
    assert result["client_listen_id"] == str(listen_id) and result["status"] != "rejected", result
    assert await _listen_tracks(pair.stack, user_id) == [pair.survivor]


# --- 3. lote mixto --------------------------------------------------------------------------------


async def test_lote_con_la_vieja_y_la_superviviente_a_la_vez(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    base = datetime.now(timezone.utc) - timedelta(minutes=30)
    items = [
        _item(pair.absorbed, started_at=base),
        _item(pair.survivor, started_at=base + timedelta(minutes=5)),
    ]
    response = await pair.stack.client.post(_LISTENS, json={"items": items}, headers=header)
    assert response.status_code == 200
    statuses = [r["status"] for r in response.json()["results"]]
    assert "rejected" not in statuses, statuses
    assert await _listen_tracks(pair.stack, user_id) == [pair.survivor, pair.survivor]


# --- 4. playlist ----------------------------------------------------------------------------------


async def test_crear_playlist_con_pista_inicial_vieja_anade_la_superviviente(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    response = await pair.stack.client.post(
        _PLAYLISTS, json={"name": "Mi lista", "initial_track_id": str(pair.absorbed)}, headers=header
    )
    assert response.status_code == 201, response.text
    assert await _playlist_tracks(pair.stack, user_id) == [pair.survivor]


async def test_anadir_item_con_id_viejo_anade_la_superviviente(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    created = await pair.stack.client.post(_PLAYLISTS, json={"name": "Mi lista"}, headers=header)
    assert created.status_code == 201, created.text
    response = await pair.stack.client.post(
        f"{_PLAYLISTS}/{created.json()['id']}/items",
        json={"track_id": str(pair.absorbed)},
        headers=header,
    )
    assert response.status_code == 201, response.text
    assert await _playlist_tracks(pair.stack, user_id) == [pair.survivor]


# --- 5. sin fusion --------------------------------------------------------------------------------


async def test_sin_fusion_las_cuatro_rutas_se_comportan_como_siempre(
    pair: _Pair, lastfm: Lastfm
) -> None:
    user_id, header, _ = await _linked_user(pair.stack)
    client = pair.stack.client
    assert (await _post(pair.stack, lastfm, header, pair.plain)).status_code == 204
    [params] = lastfm.requests
    assert params["track"] == "Pista"
    listened = await client.post(_LISTENS, json={"items": [_item(pair.plain)]}, headers=header)
    assert "rejected" not in [r["status"] for r in listened.json()["results"]]
    created = await client.post(
        _PLAYLISTS, json={"name": "A", "initial_track_id": str(pair.plain)}, headers=header
    )
    assert created.status_code == 201
    added = await client.post(
        f"{_PLAYLISTS}/{created.json()['id']}/items",
        json={"track_id": str(pair.plain), "allow_duplicate": True},
        headers=header,
    )
    assert added.status_code == 201
    assert await _listen_tracks(pair.stack, user_id) == [pair.plain]
    assert await _playlist_tracks(pair.stack, user_id) == [pair.plain, pair.plain]


# --- 6. conteo ------------------------------------------------------------------------------------


async def test_lote_de_50_escuchas_resuelve_con_una_consulta_no_con_cincuenta(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cuenta sentencias SQL reales de resolucion (las que leen `merged_into_id`) durante el POST.

    Mide solo la resolucion: la visibilidad por item (N+1 anterior a M24d) no menciona esa columna.
    Sin fusiones en el lote, la plural cuesta 1 consulta y una por item costaria 50.
    """
    _, header = await pair.stack.login()
    base = datetime.now(timezone.utc) - timedelta(hours=2)
    items = [_item(pair.plain, started_at=base + timedelta(seconds=i)) for i in range(50)]
    resolutions: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        # La visibilidad por item tambien nombra la columna: solo cuentan las del resolvedor.
        if statement.startswith(_RESOLVER_SQL_PREFIXES):
            resolutions.append(statement)

    calls: list[int] = []
    real = resolve_live_track_ids

    async def spy(connection, track_ids):  # type: ignore[no-untyped-def]
        calls.append(len(track_ids))
        return await real(connection, track_ids)

    monkeypatch.setattr(listens_module, "resolve_live_track_ids", spy)
    event.listen(Engine, "before_cursor_execute", count)
    try:
        response = await pair.stack.client.post(_LISTENS, json={"items": items}, headers=header)
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    assert response.status_code == 200
    assert "rejected" not in [r["status"] for r in response.json()["results"]]
    assert calls == [50]
    assert len(resolutions) == 1
