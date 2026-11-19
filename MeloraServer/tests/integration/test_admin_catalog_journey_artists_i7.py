"""I7 (M24d-2): el viaje completo del admin con artistas, encadenado por las rutas HTTP.

Las cinco rutas de artista ya tienen su prueba aislada. Lo que ninguna ve son los desajustes de contrato ENTRE pasos,
asi que aqui cada paso usa el dato que devolvio el anterior (ids, `pair_key`, superviviente sugerido, `merge_id`) en
vez de uno fabricado por la prueba.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.integration.test_admin_catalog_duplicates import _DISMISS, _UNDISMISS  # noqa: F401
from tests.integration.test_admin_catalog_duplicates_artists import _Artists
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_BASE = "/api/v1/admin/catalog"


@pytest.fixture
async def artists(env: _Env) -> AsyncIterator[_Artists]:
    seeded = _Artists(env)
    try:
        yield seeded
    finally:
        params = {"ids": seeded.artist_ids}
        async with env.owner_engine.begin() as connection:
            merges = "(SELECT id FROM catalog_merge WHERE absorbed_id = ANY(:ids) OR survivor_id = ANY(:ids))"
            await connection.execute(text(f"DELETE FROM catalog_merge_moved_row WHERE merge_id IN {merges}"), params)
            await connection.execute(
                text("DELETE FROM catalog_merge WHERE absorbed_id = ANY(:ids) OR survivor_id = ANY(:ids)"), params
            )
        await seeded.cleanup()


async def _pairs(client: httpx.AsyncClient, admin: _Account) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{_BASE}/duplicates", params={"kind": "artist", "limit": 50}, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["pair_key"]: item for item in response.json()["items"]}


async def _registry(client: httpx.AsyncClient, admin: _Account) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{_BASE}/merges", params={"kind": "artist", "limit": 50}, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["merge_id"]: item for item in response.json()["items"]}


async def test_artist_journey_list_preview_merge_registry_undo_and_back_in_the_list(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("journey")
    seeded_a, seeded_b = await artists.artist(name), await artists.artist(name)
    for _ in range(2):
        await artists.track(seeded_a)
    await artists.track(seeded_b)

    # 1. La lista: el par, sus ids y los recuentos de cada lado.
    listed = await _pairs(client, admin)
    candidates = [pair for pair in listed.values() if {pair["a"]["id"], pair["b"]["id"]} == {str(seeded_a), str(seeded_b)}]
    assert len(candidates) == 1, sorted(listed)
    pair = candidates[0]
    pair_key = pair["pair_key"]
    list_counts = {pair["a"]["id"]: pair["a"]["track_count"], pair["b"]["id"]: pair["b"]["track_count"]}
    assert list_counts == {str(seeded_a): 2, str(seeded_b): 1}

    # 2. La vista previa, con los ids que devolvio la lista (el lado `a` se absorbe en el `b`).
    absorbed_id, into_id = pair["a"]["id"], pair["b"]["id"]
    preview = await client.get(f"{_BASE}/artist/{absorbed_id}/merge-preview", params={"into": into_id}, headers=admin.headers)
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["blocked"] is None, preview_body
    # D-378/S14: la lista y la vista previa cuentan las pistas con la misma definicion.
    assert preview_body["absorbed"]["track_count"] == list_counts[absorbed_id]
    assert preview_body["survivor"]["track_count"] == list_counts[into_id]
    survivor_id = preview_body["suggested_survivor_id"]
    assert survivor_id in (absorbed_id, into_id)
    absorbed_id = into_id if survivor_id == absorbed_id else absorbed_id

    # 3. El merge, con el superviviente que sugirio la vista previa.
    merged = await client.post(f"{_BASE}/artist/{absorbed_id}/merge", json={"into_id": survivor_id}, headers=admin.headers)
    assert merged.status_code == 200, merged.text
    assert merged.json()["survivor_id"] == survivor_id
    merge_id = merged.json()["merge_id"]

    # 4. El par ya no esta en la lista.
    assert pair_key not in await _pairs(client, admin)

    # 5. El registro tiene la fila con el `merge_id` del paso 3.
    row = (await _registry(client, admin))[merge_id]
    assert (row["can_undo"], row["undone_at"]) == (True, None), row

    # 6. Deshacer con ese mismo `merge_id`.
    undone = await client.post(f"{_BASE}/merges/{merge_id}/undo", headers=admin.headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["merge_id"] == merge_id

    # 7. El par vuelve con el MISMO `pair_key`, y con los recuentos de antes.
    back = await _pairs(client, admin)
    assert pair_key in back
    assert {back[pair_key]["a"]["id"]: back[pair_key]["a"]["track_count"],
            back[pair_key]["b"]["id"]: back[pair_key]["b"]["track_count"]} == list_counts

    # 8. La fila sigue en el registro, ahora deshecha.
    row = (await _registry(client, admin))[merge_id]
    assert row["undone_at"] is not None, row
    assert row["can_undo"] is False, row


async def test_artist_dismissal_journey_uses_the_pair_key_from_the_list_in_both_directions(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("dismiss-journey")
    await artists.artist(name)
    await artists.artist(name)
    mine = [pair for pair in (await _pairs(client, admin)).values() if pair["a"]["name"] == name]
    assert len(mine) == 1
    pair = mine[0]
    body = {"kind": "artist", "a_id": pair["a"]["id"], "b_id": pair["b"]["id"]}

    assert (await client.post(f"{_BASE}/duplicates/dismiss", json=body, headers=admin.headers)).status_code == 204
    assert pair["pair_key"] not in await _pairs(client, admin)

    assert (await client.post(f"{_BASE}/duplicates/undismiss", json=body, headers=admin.headers)).status_code == 204
    assert pair["pair_key"] in await _pairs(client, admin)
