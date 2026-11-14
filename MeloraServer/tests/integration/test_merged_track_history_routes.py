"""M24d S4b-1: el historial con escuchas de una pista **fusionada**.

`listen` no se reescribe al fusionar (spec m24d-merge §4.2): las escuchas de la absorbida (A) conservan su id.
`list_history` las resuelve a la superviviente (B) en la lectura. Los consumidores deduplican por `track_id`
(`dict.fromkeys`), asi que la resolucion tiene que ocurrir **antes**: si no, B llegaria dos veces a las
proyecciones. Eso no se ve en el JSON (una fila por escucha), de modo que se espia la lista de ids que cada ruta
pasa a `load_track_projections` / `load_local_track_metadata`.

La fusion se pone a mano (rol propietario). Una pista sin audio no es visible por si sola: B lleva audio y album.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from melora.interfaces.http.routes import history as history_module
from melora.interfaces.http.routes import lastfm_recent as lastfm_recent_module
from melora.interfaces.http.routes import recently_played as recently_played_module
from melora.playback import history_store
from tests.integration.test_lastfm_recent_route import RECENT as LASTFM_RECENT
from tests.integration.test_lastfm_recent_route import _linked, _listened, _tombstone
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401
from tests.integration.test_merged_track_playback_routes import _Pair, pair  # noqa: F401

_HISTORY = "/api/v1/me/history"
_RECENTLY_PLAYED = "/api/v1/me/recently-played"
_RESOLVER_SQL_PREFIXES = (
    "SELECT merged_into_id FROM track WHERE id",
    "SELECT id, merged_into_id FROM track WHERE id",
)


def _ago(**kwargs: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kwargs)


def _spy_ids(monkeypatch: pytest.MonkeyPatch, module, name: str, argument: str) -> list[list[uuid.UUID]]:  # type: ignore[no-untyped-def]
    """Registra la lista de ids que la ruta pasa a `name` (por nombre de argumento) y delega en la real."""
    seen: list[list[uuid.UUID]] = []
    real = getattr(module, name)

    async def spy(*args, **kwargs):  # type: ignore[no-untyped-def]
        seen.append(list(kwargs[argument]) if argument in kwargs else list(args[1]))
        return await real(*args, **kwargs)

    monkeypatch.setattr(module, name, spy)
    return seen


# --- 1. las escuchas de A salen como B ------------------------------------------------------------


async def test_historial_muestra_las_escuchas_de_la_absorbida_como_la_superviviente(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    world = pair.stack.world
    await world.listen(user_id, pair.absorbed, _ago(minutes=30))
    await world.listen(user_id, pair.survivor, _ago(minutes=20))

    response = await pair.stack.client.get(_HISTORY, headers=header)

    assert response.status_code == 200, response.text
    tracks = [item["row"]["track"]["id"] for item in response.json()["items"]]
    assert tracks == [str(pair.survivor), str(pair.survivor)]


async def test_recently_played_resuelve_la_escucha_de_la_absorbida_al_album_de_la_superviviente(
    pair: _Pair,
) -> None:
    """A no tiene album: sin resolver, su escucha `search` no cae en ningun album y se pierde."""
    user_id, header = await pair.stack.login()
    await pair.stack.world.listen(user_id, pair.absorbed, _ago(minutes=30))

    response = await pair.stack.client.get(_RECENTLY_PLAYED, headers=header)

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["kind"] for item in items] == ["album"], items


# --- 2. y UNA SOLA VEZ en lo que cada ruta deduplica ----------------------------------------------


async def test_history_pasa_a_la_superviviente_una_sola_vez_a_las_proyecciones(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id, header = await pair.stack.login()
    world = pair.stack.world
    await world.listen(user_id, pair.absorbed, _ago(minutes=30))
    await world.listen(user_id, pair.survivor, _ago(minutes=20))
    seen = _spy_ids(monkeypatch, history_module, "load_track_projections", "track_ids")

    response = await pair.stack.client.get(_HISTORY, headers=header)

    assert response.status_code == 200, response.text
    assert seen == [[pair.survivor]]


async def test_recently_played_pasa_a_la_superviviente_una_sola_vez_a_los_metadatos(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id, header = await pair.stack.login()
    world = pair.stack.world
    await world.listen(user_id, pair.absorbed, _ago(minutes=30))
    await world.listen(user_id, pair.survivor, _ago(minutes=20))
    seen = _spy_ids(monkeypatch, recently_played_module, "load_local_track_metadata", "track_ids")

    response = await pair.stack.client.get(_RECENTLY_PLAYED, headers=header)

    assert response.status_code == 200, response.text
    assert seen and seen[0] == [pair.survivor]


async def test_lastfm_recent_pasa_a_la_superviviente_una_sola_vez_a_las_proyecciones(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Esta ruta no lee `history_store`: `list_recent_accepted` ya resuelve (CTE). Guarda la no-regresion."""
    user_id, header = await _linked(pair.stack)
    for track, minutes_ago in ((pair.absorbed, 30), (pair.survivor, 20)):
        listen_id = await _listened(pair.stack, user_id, track, minutes_ago)
        await _tombstone(pair.stack, user_id, listen_id, minutes_ago=minutes_ago)
    seen = _spy_ids(monkeypatch, lastfm_recent_module, "load_track_projections", "track_ids")

    response = await pair.stack.client.get(LASTFM_RECENT, headers=header)

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 2
    assert seen == [[pair.survivor]]


# --- 3. sin fusion --------------------------------------------------------------------------------


async def test_sin_fusion_el_historial_no_cambia(pair: _Pair) -> None:
    user_id, header = await pair.stack.login()
    world = pair.stack.world
    await world.listen(user_id, pair.plain, _ago(minutes=30))
    await world.listen(user_id, pair.survivor, _ago(minutes=20))

    response = await pair.stack.client.get(_HISTORY, headers=header)

    assert response.status_code == 200, response.text
    tracks = [item["row"]["track"]["id"] for item in response.json()["items"]]
    assert tracks == [str(pair.survivor), str(pair.plain)]


# --- 4. conteo ------------------------------------------------------------------------------------


async def test_pagina_de_50_escuchas_resuelve_en_dos_consultas_no_en_cincuenta(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cuenta sentencias SQL reales del resolvedor y espia la llamada plural durante el GET.

    25 escuchas de A y 25 de una pista sin fusionar: un nivel de salto (todos) + otro (B) = 2 consultas, y una
    sola llamada al resolvedor con los 2 ids distintos. Una por escucha costaria 50.
    """
    user_id, header = await pair.stack.login()
    world = pair.stack.world
    for index in range(50):
        track = pair.absorbed if index % 2 else pair.plain
        await world.listen(user_id, track, _ago(minutes=100, seconds=-index))
    statements: list[str] = []
    calls: list[int] = []
    real = history_store.resolve_live_track_ids

    async def spy(connection, track_ids):  # type: ignore[no-untyped-def]
        calls.append(len(track_ids))
        return await real(connection, track_ids)

    def count(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        if statement.startswith(_RESOLVER_SQL_PREFIXES):
            statements.append(statement)

    monkeypatch.setattr(history_store, "resolve_live_track_ids", spy)
    event.listen(Engine, "before_cursor_execute", count)
    try:
        response = await pair.stack.client.get(f"{_HISTORY}?limit=50", headers=header)
    finally:
        event.remove(Engine, "before_cursor_execute", count)

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 50
    assert calls == [2]
    assert len(statements) == 2
