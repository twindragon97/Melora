"""M24d S4a-3, ruta 10: `POST /tracks/{A}/resolution` con el id de una pista **fusionada**.

Antes daba `404` (`target_source` filtra `merged_into_id IS NULL`, y es lo correcto para las lecturas).
La ruta resuelve el salto en su borde: la consulta recibe ya a B. La fusión se pone a mano.
"""

from __future__ import annotations

import uuid

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_matching_routes import (  # noqa: F401
    _client,
    _cuenta,
    _entrar,
    _exact_candidate,
    _FakeProvider,
    _migrated,
    _owner_execute,
    _owner_rows,
    _sembrar_pista,
)


async def _fuse(settings: Settings, absorbed: uuid.UUID, survivor: uuid.UUID) -> None:
    await _owner_execute(
        settings,
        "UPDATE track SET merged_into_id = :b WHERE id = :a",
        {"a": absorbed, "b": survivor},
    )


async def _recordings(settings: Settings, track_id: uuid.UUID):
    return await _owner_rows(
        settings, "SELECT video_id FROM track_recording WHERE track_id = :id", {"id": track_id}
    )


async def test_resolucion_con_id_viejo_no_da_404_y_trabaja_sobre_la_superviviente(
    test_db_env: Settings,
) -> None:
    absorbed = await _sembrar_pista(test_db_env)
    survivor = await _sembrar_pista(test_db_env)
    await _fuse(test_db_env, absorbed, survivor)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider((_exact_candidate("ccccccccccc"),)))

    async with _client(app) as client:
        headers = await _entrar(client, await _cuenta(test_db_env))
        response = await client.post(f"/api/v1/tracks/{absorbed}/resolution", headers=headers)

    assert response.status_code == 201, response.text
    assert response.json()["state"] == "resolved_auto"
    assert await _recordings(test_db_env, survivor) == [{"video_id": "ccccccccccc"}]
    assert await _recordings(test_db_env, absorbed) == []


async def test_sin_fusion_la_resolucion_trabaja_sobre_la_pista_pedida(test_db_env: Settings) -> None:
    track = await _sembrar_pista(test_db_env)
    other = await _sembrar_pista(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider((_exact_candidate("ddddddddddd"),)))

    async with _client(app) as client:
        headers = await _entrar(client, await _cuenta(test_db_env))
        response = await client.post(f"/api/v1/tracks/{track}/resolution", headers=headers)

    assert response.status_code == 201, response.text
    assert response.json()["state"] == "resolved_auto"
    assert await _recordings(test_db_env, track) == [{"video_id": "ddddddddddd"}]
    assert await _recordings(test_db_env, other) == []
