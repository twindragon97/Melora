"""M24d S4a-1: las tres rutas de Liked con el id de una pista **fusionada** (m24d-merge §2.6.1).

La absorbida (A) queda con `merged_into_id` apuntando a la superviviente (B); el cliente
instalado sigue mandando A. La fusión se pone a mano con el rol propietario: estas pruebas
miden las rutas, no la función del merge.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import event, text

from melora.acquisition.store import resolve_live_track_ids
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.seed_playback import (
    enlazar,
    insertar_asset,
    insertar_pista,
    motor_propietario,
)
from tests.integration.test_library_liked_routes import _CONTAINS, _LIKED, _login


@dataclass
class _World:
    client: httpx.AsyncClient
    engine: object
    user_id: uuid.UUID
    headers: dict[str, str]
    absorbed: uuid.UUID
    survivor: uuid.UUID
    plain: uuid.UUID

    async def likes_of(self, track_id: uuid.UUID) -> int:
        async with self.engine.connect() as connection:  # type: ignore[attr-defined]
            return (
                await connection.execute(
                    text("SELECT count(*) FROM track_like WHERE user_id = :u AND track_id = :t"),
                    {"u": self.user_id, "t": track_id},
                )
            ).scalar_one()

    async def like_directly(self, track_id: uuid.UUID) -> None:
        async with self.engine.begin() as connection:  # type: ignore[attr-defined]
            await connection.execute(
                text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
                {"u": self.user_id, "t": track_id},
            )


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings) -> AsyncIterator[_World]:
    engine = motor_propietario(test_db_env)
    app = create_app(catalog_provider_factory=lambda: None)
    async with engine.begin() as connection:
        absorbed = await insertar_pista(connection)
        survivor = await insertar_pista(connection)
        plain = await insertar_pista(connection)
        # Sin audio una pista suelta no es "añadible" (el `PUT` daría 404 aun sin fusión).
        assets = [await insertar_asset(connection) for _ in (survivor, plain)]
        for track_id, asset_id in zip((survivor, plain), assets):
            await enlazar(
                connection, track_id, asset_id, is_primary=True, bound_at=datetime.now(timezone.utc)
            )
        await connection.execute(
            text("UPDATE track SET merged_into_id = :b WHERE id = :a"),
            {"a": absorbed, "b": survivor},
        )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            user_id, headers = await _login(test_db_env, client)
            yield _World(client, engine, user_id, headers, absorbed, survivor, plain)
    finally:
        ids = {"a": absorbed, "b": survivor, "c": plain}
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM track_like WHERE track_id IN (:a, :b, :c)"), ids
            )
            await connection.execute(
                text("DELETE FROM track_asset WHERE track_id IN (:b, :c)"), ids
            )
            await connection.execute(
                text("DELETE FROM audio_asset WHERE id = ANY(:assets)"), {"assets": assets}
            )
            await connection.execute(text("DELETE FROM track WHERE id = :a"), ids)
            await connection.execute(text("DELETE FROM track WHERE id IN (:b, :c)"), ids)
        await engine.dispose()


async def test_delete_con_id_viejo_quita_el_like_de_la_superviviente(world: _World) -> None:
    await world.like_directly(world.survivor)
    response = await world.client.delete(
        _LIKED, params={"id": str(world.absorbed)}, headers=world.headers
    )
    assert response.status_code == 204
    assert await world.likes_of(world.survivor) == 0


async def test_put_con_id_viejo_no_da_404_y_deja_el_like_en_la_superviviente(
    world: _World,
) -> None:
    response = await world.client.put(
        _LIKED, params={"id": str(world.absorbed)}, headers=world.headers
    )
    assert response.status_code == 200
    assert await world.likes_of(world.survivor) == 1
    assert await world.likes_of(world.absorbed) == 0


async def test_contains_responde_con_la_clave_pedida(world: _World) -> None:
    await world.like_directly(world.survivor)
    response = await world.client.get(
        _CONTAINS, params={"ids": str(world.absorbed)}, headers=world.headers
    )
    assert response.status_code == 200
    assert response.json() == {"liked": {str(world.absorbed): True}}


async def test_contains_dos_ids_que_resuelven_a_la_misma_superviviente(world: _World) -> None:
    await world.like_directly(world.survivor)
    response = await world.client.get(
        _CONTAINS,
        params={"ids": f"{world.absorbed},{world.survivor}"},
        headers=world.headers,
    )
    assert response.json() == {"liked": {str(world.absorbed): True, str(world.survivor): True}}


async def test_sin_fusion_las_tres_rutas_se_comportan_como_siempre(world: _World) -> None:
    put = await world.client.put(_LIKED, params={"id": str(world.plain)}, headers=world.headers)
    assert put.status_code == 200
    assert await world.likes_of(world.plain) == 1
    contains = await world.client.get(
        _CONTAINS, params={"ids": f"{world.plain},{world.survivor}"}, headers=world.headers
    )
    assert contains.json() == {"liked": {str(world.plain): True, str(world.survivor): False}}
    delete = await world.client.delete(
        _LIKED, params={"id": str(world.plain)}, headers=world.headers
    )
    assert delete.status_code == 204
    assert await world.likes_of(world.plain) == 0


async def _statements_to_resolve(world: _World, track_ids: list[uuid.UUID]) -> tuple[int, dict]:
    statements: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        statements.append(statement)

    sync_engine = world.engine.sync_engine  # type: ignore[attr-defined]
    event.listen(sync_engine, "before_cursor_execute", count)
    try:
        async with world.engine.connect() as connection:  # type: ignore[attr-defined]
            resolved = await resolve_live_track_ids(connection, track_ids)
    finally:
        event.remove(sync_engine, "before_cursor_execute", count)
    return len(statements), resolved


async def test_resolver_un_lote_no_cuesta_mas_consultas_que_un_id(world: _World) -> None:
    """El N+1 de `contains` (hasta 50 ids): las consultas dependen de los saltos, no de los ids."""
    others = [uuid.uuid4() for _ in range(49)]
    one_plain, _ = await _statements_to_resolve(world, [world.plain])
    fifty_plain, _ = await _statements_to_resolve(world, [world.plain, *others])
    fifty_with_merge, resolved = await _statements_to_resolve(
        world, [world.absorbed, world.plain, *others]
    )
    assert (one_plain, fifty_plain) == (1, 1)
    assert fifty_with_merge == 2
    assert resolved[world.absorbed] == world.survivor
    assert all(resolved[other] == other for other in others)
