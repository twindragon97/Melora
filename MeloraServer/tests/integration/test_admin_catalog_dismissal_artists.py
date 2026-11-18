"""Descartar y restaurar pares de artistas por `POST .../dismiss|undismiss` contra `melora_ci` (M24d-2, S12-5t).

La tabla `catalog_duplicate_dismissal` se comparte con las pistas y lo único que separa las dos listas es la columna
`kind`. Por eso la prueba que importa es la del aislamiento, en los dos sentidos.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from tests.integration.test_admin_catalog_duplicates import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _DISMISS,
    _LIST,
    _UNDISMISS,
    _Catalog,
    _items as _track_items,
    _key,
    catalog,
)
from tests.integration.test_admin_catalog_duplicates_artists import (  # noqa: F401
    _Artists,
    _items as _artist_items,
    artists,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401
    _Env,
    _account,
    client,
    env,
)


def _body(kind: str, first: uuid.UUID, second: uuid.UUID) -> dict[str, str]:
    return {"kind": kind, "a_id": str(first), "b_id": str(second)}


async def _artist_pair(artists: _Artists, label: str) -> tuple[uuid.UUID, uuid.UUID]:
    name = artists.name(label)
    return await artists.artist(name), await artists.artist(name)


async def test_artist_pair_is_dismissed_and_restored_through_the_route(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    first, second = await _artist_pair(artists, "roundtrip")
    key = _key(first, second)
    assert key in await _artist_items(client, admin.headers)

    # El cliente no ordena el par: se manda al revés a propósito.
    response = await client.post(_DISMISS, json=_body("artist", second, first), headers=admin.headers)
    assert response.status_code == 204, response.text
    assert key not in await _artist_items(client, admin.headers)
    assert key in await _artist_items(client, admin.headers, dismissed="true")

    response = await client.post(_UNDISMISS, json=_body("artist", first, second), headers=admin.headers)
    assert response.status_code == 204, response.text
    assert key in await _artist_items(client, admin.headers)
    assert key not in await _artist_items(client, admin.headers, dismissed="true")


async def test_dismissing_artists_does_not_touch_the_track_list_and_the_other_way_round(
    env: _Env, client: httpx.AsyncClient, artists: _Artists, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_a, artist_b = await _artist_pair(artists, "isolation")
    track_a, track_b = await catalog.pair(0)
    artist_key, track_key = _key(artist_a, artist_b), _key(track_a, track_b)

    # Sentido 1: descartar artistas deja la lista de pistas intacta.
    assert (await client.post(_DISMISS, json=_body("artist", artist_a, artist_b), headers=admin.headers)).status_code == 204
    assert artist_key not in await _artist_items(client, admin.headers)
    assert track_key in await _track_items(client, admin.headers)
    assert track_key not in await _track_items(client, admin.headers, dismissed="true")

    # Sentido 2: descartar pistas deja la de artistas como estaba, y restaurar pistas no devuelve el artista.
    assert (await client.post(_DISMISS, json=_body("track", track_a, track_b), headers=admin.headers)).status_code == 204
    assert track_key not in await _track_items(client, admin.headers)
    assert artist_key not in await _artist_items(client, admin.headers)
    assert artist_key in await _artist_items(client, admin.headers, dismissed="true")
    assert (await client.post(_UNDISMISS, json=_body("track", track_a, track_b), headers=admin.headers)).status_code == 204
    assert track_key in await _track_items(client, admin.headers)
    assert artist_key in await _artist_items(client, admin.headers, dismissed="true")

    # Y restaurar artistas no toca a las pistas descartadas.
    assert (await client.post(_DISMISS, json=_body("track", track_a, track_b), headers=admin.headers)).status_code == 204
    assert (await client.post(_UNDISMISS, json=_body("artist", artist_a, artist_b), headers=admin.headers)).status_code == 204
    assert artist_key in await _artist_items(client, admin.headers)
    assert track_key not in await _track_items(client, admin.headers)
    assert track_key in await _track_items(client, admin.headers, dismissed="true")


async def test_artist_dismissal_is_audited_with_resource_type_artist(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    first, second = await _artist_pair(artists, "audit")
    key = _key(first, second)

    assert (await client.post(_DISMISS, json=_body("artist", first, second), headers=admin.headers)).status_code == 204
    assert (await client.post(_UNDISMISS, json=_body("artist", first, second), headers=admin.headers)).status_code == 204

    async with env.owner_engine.begin() as connection:
        rows = (
            await connection.execute(
                text("SELECT action, resource_type, resource_id FROM audit_event WHERE resource_id = :k ORDER BY occurred_at"),
                {"k": key},
            )
        ).mappings().all()
    assert [(row["action"], row["resource_type"], row["resource_id"]) for row in rows] == [
        ("catalog.duplicate.dismissed", "artist", key),
        ("catalog.duplicate.undismissed", "artist", key),
    ]


async def test_errors_speak_of_artists_and_not_of_tracks(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    first, _second = await _artist_pair(artists, "errors")

    for path in (_DISMISS, _UNDISMISS):
        same = await client.post(path, json=_body("artist", first, first), headers=admin.headers)
        missing = await client.post(path, json=_body("artist", first, uuid.uuid4()), headers=admin.headers)

        assert same.status_code == 422, same.text
        assert same.json()["code"] == "validation_error"
        assert "artistas" in same.json()["detail"] and "pistas" not in same.json()["detail"]
        assert missing.status_code == 404, missing.text
        assert missing.json()["code"] == "not_found"
        assert "artistas" in missing.json()["detail"] and "pistas" not in missing.json()["detail"]


async def test_a_track_id_is_not_an_artist_id(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    """El servicio cuenta filas en `artist` para `kind=artist`: dos ids de pista no valen."""
    admin = await _account(env, "owner")
    first, second = await catalog.pair(0)

    response = await client.post(_DISMISS, json=_body("artist", first, second), headers=admin.headers)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "not_found"
