"""S12-2t (M24d-2): deshacer un merge de ARTISTA a traves de la ruta `POST /admin/catalog/merges/{id}/undo`.

`MergeUndo` era de pistas en duro y desde S12-2 acepta artistas. Las pruebas de las rutas de fusion eran todas de
pistas. Aqui se crea un merge de artista real (auditoria + `catalog_merge_artists` con el rol de la app).

No se prueban dos casos por ser inconstruibles (medido): un merge posterior de otro `kind` no puede bloquear porque
`later.survivor_id`/`absorbed_id` serian ids de tablas distintas; y un `kind` desconocido no se puede insertar por
`ck_catalog_merge_kind`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.integration.seed_merged_artist import insertar_artista, sembrar
from tests.integration.test_catalog_merge_artists_lock import _CALL_SQL, _INSERT_AUDIT_SQL
from tests.integration.test_admin_catalog_duplicates import _Catalog
from tests.integration.test_admin_catalog_merges import (  # noqa: F401  (fixture `catalog`)
    _merge,
    _tracks,
    catalog,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _account,
    _Env,
    client,
    env,
)

_MERGES = "/api/v1/admin/catalog/merges"
_NAME_PREFIX = "s12-2t-"


@pytest.fixture
async def artistas(env: _Env) -> AsyncIterator[list[uuid.UUID]]:
    """Tres artistas vivos con nombre unico (la consulta de candidatos mira todo el catalogo)."""
    ids: list[uuid.UUID] = []

    async def fill(connection) -> None:
        for _ in range(3):
            ids.append(await insertar_artista(connection, f"{_NAME_PREFIX}{uuid.uuid4().hex}"))

    await sembrar(env.settings, fill)
    try:
        yield ids
    finally:
        async with env.owner_engine.begin() as connection:
            params = {"ids": ids}
            await connection.execute(
                text("DELETE FROM catalog_merge WHERE absorbed_id = ANY(:ids) OR survivor_id = ANY(:ids)"), params
            )
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:ids)"), params)


async def _fusionar(env: _Env, admin: _Account, absorbed: uuid.UUID, survivor: uuid.UUID) -> uuid.UUID:
    """Merge REAL de artistas, confirmado, con el rol de la app. Devuelve el `merge_id`."""
    merge_id = uuid.uuid4()
    app_engine = create_async_engine(env.settings.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as connection:
            await connection.execute(
                _INSERT_AUDIT_SQL,
                {
                    "id": uuid.uuid4(),
                    "resource_id": str(absorbed),
                    "user_id": admin.user_id,
                    "session_id": admin.session_id,
                    "summary": json.dumps({"merge_id": str(merge_id)}),
                },
            )
            await connection.execute(
                _CALL_SQL,
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
            )
    finally:
        await app_engine.dispose()
    return merge_id


async def _rows(env: _Env, sql: str, **params: Any) -> list[Any]:
    async with env.owner_engine.begin() as connection:
        return list((await connection.execute(text(sql), params)).all())


async def test_undo_of_an_artist_merge_through_the_route_writes_the_artist_audit_action(
    env: _Env, client: httpx.AsyncClient, artistas: list[uuid.UUID]
) -> None:
    admin = await _account(env, "owner")
    absorbed, _, survivor = artistas
    merge_id = await _fusionar(env, admin, absorbed, survivor)
    assert (await _rows(env, "SELECT merged_into_id FROM artist WHERE id = :i", i=absorbed))[0][0] == survivor

    response = await client.post(f"{_MERGES}/{merge_id}/undo", headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json()["merge_id"] == str(merge_id)
    assert (await _rows(env, "SELECT merged_into_id FROM artist WHERE id = :i", i=absorbed))[0][0] is None
    assert (await _rows(env, "SELECT undone_at FROM catalog_merge WHERE id = :i", i=merge_id))[0][0] is not None
    # Lo que discrimina: la accion exacta de la fila que escribio la ruta. Con la de pistas la funcion responde
    # `P0M20`; y relajar la exigencia de la funcion haria pasar los asertos de arriba sin esto.
    actions = [
        row[0]
        for row in await _rows(
            env,
            "SELECT action FROM audit_event WHERE resource_type = 'catalog_merge' AND resource_id = :r",
            r=str(merge_id),
        )
    ]
    assert actions == ["catalog.artist.merge_undone"], actions


async def test_a_later_artist_merge_on_the_same_survivor_blocks_the_undo(
    env: _Env, client: httpx.AsyncClient, artistas: list[uuid.UUID]
) -> None:
    admin = await _account(env, "owner")
    a, c, b = artistas
    first = await _fusionar(env, admin, a, b)
    second = await _fusionar(env, admin, c, b)

    blocked = await client.post(f"{_MERGES}/{first}/undo", headers=admin.headers)

    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "merge.undo_blocked"
    assert blocked.json()["reason"] == "later_merge"
    assert blocked.json()["blocking_merge_id"] == str(second)
    # El rechazo deshace la transaccion: el primero sigue absorbido y sin `undone_at`.
    assert (await _rows(env, "SELECT merged_into_id FROM artist WHERE id = :i", i=a))[0][0] == b
    assert (await _rows(env, "SELECT undone_at FROM catalog_merge WHERE id = :i", i=first))[0][0] is None


async def _artist_registry(client: httpx.AsyncClient, admin: _Account) -> dict[str, dict[str, Any]]:
    response = await client.get(_MERGES, params={"kind": "artist", "limit": 50}, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["merge_id"]: item for item in response.json()["items"]}


async def test_artist_registry_verdict_matches_what_the_undo_does(
    env: _Env, client: httpx.AsyncClient, artistas: list[uuid.UUID]
) -> None:
    """§2.4: no se prueba el registro aislado. Lo que dice el registro es lo que pasa al pulsar undo; si dijera
    «se puede» y la ruta respondiera 409, el admin pulsaria un boton que falla."""
    admin = await _account(env, "owner")
    a, c, b = artistas
    first = await _fusionar(env, admin, a, b)

    clean = (await _artist_registry(client, admin))[str(first)]
    assert (clean["can_undo"], clean["undo_blocked_by"]) == (True, None), clean

    # Segundo merge posterior sobre el mismo superviviente: el registro bloquea el primero.
    second = await _fusionar(env, admin, c, b)
    registry = await _artist_registry(client, admin)
    assert (registry[str(first)]["can_undo"], registry[str(first)]["undo_blocked_by"]) == (False, "later_merge")
    assert (registry[str(second)]["can_undo"], registry[str(second)]["undo_blocked_by"]) == (True, None)

    blocked = await client.post(f"{_MERGES}/{first}/undo", headers=admin.headers)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["reason"] == "later_merge"

    # Y el sentido positivo: el que el registro dice que se puede, se puede.
    done = await client.post(f"{_MERGES}/{second}/undo", headers=admin.headers)
    assert done.status_code == 200, done.text
    after = (await _artist_registry(client, admin))[str(first)]
    assert (after["can_undo"], after["undo_blocked_by"]) == (True, None), after
    assert (await client.post(f"{_MERGES}/{first}/undo", headers=admin.headers)).status_code == 200


async def test_artist_registry_shape_exposes_only_id_name_artwork(
    env: _Env, client: httpx.AsyncClient, artistas: list[uuid.UUID]
) -> None:
    admin = await _account(env, "owner")
    absorbed, _, survivor = artistas
    merge_id = await _fusionar(env, admin, absorbed, survivor)

    item = (await _artist_registry(client, admin))[str(merge_id)]

    assert item["kind"] == "artist"
    # Conjunto exacto: una fuga futura de datos de oyente saldria roja.
    assert set(item["absorbed"]) == {"id", "name", "artwork"}, item["absorbed"]
    assert set(item["survivor"]) == {"id", "name", "artwork"}, item["survivor"]
    assert item["absorbed"]["id"] == str(absorbed) and item["survivor"]["id"] == str(survivor)
    assert item["absorbed"]["name"].startswith(_NAME_PREFIX)
    for key in ("actor_display_name", "merged_at", "reason", "undone_at"):
        assert key in item, key
    assert item["actor_display_name"] and item["merged_at"]
    assert item["reason"] is None and item["undone_at"] is None


async def test_artist_and_track_merges_never_appear_in_each_others_registry(
    env: _Env, client: httpx.AsyncClient, artistas: list[uuid.UUID], catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, _, survivor = artistas
    artist_merge = str(await _fusionar(env, admin, absorbed, survivor))
    t_absorbed, t_survivor = await _tracks(catalog, 2)
    track_merge = await _merge(client, admin, t_absorbed, t_survivor)

    as_artist = await _artist_registry(client, admin)
    as_track = await client.get(_MERGES, params={"kind": "track", "limit": 50}, headers=admin.headers)
    assert as_track.status_code == 200, as_track.text
    track_ids = {item["merge_id"] for item in as_track.json()["items"]}

    assert artist_merge in as_artist and track_merge not in as_artist
    assert track_merge in track_ids and artist_merge not in track_ids
    assert {item["kind"] for item in as_artist.values()} == {"artist"}
