"""M24d S4a-3, ruta 9: `POST /me/bulk-downloads/{id}/rotate` con una pista **fusionada**.

Medido: `read_item_ids_of_track` busca por `bulk_download_item.track_id` sin mirar `track.merged_into_id`, y el
merge no reescribe ese `track_id` (solo cancela los items en vuelo). El item sigue llevando el id viejo, que es el
que manda el cliente: ya funciona. Resolver el salto aquí lo ROMPERÍA (buscaría B entre items que llevan A), así
que la ruta no se toca y esta prueba lo fija. La fusión se pone a mano.
"""

from __future__ import annotations

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_bulk_download_service import _owner_execute, _Services  # noqa: F401
from tests.integration.test_rotate import (  # noqa: F401
    _eff_mismatches,
    _items,
    _migrated,
    _positions,
    _rotate_bulk,
    _seed_bulk,
)


async def test_rotar_con_el_id_de_una_pista_fusionada_sigue_funcionando(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 6)
        t = s.tracks
        # t[5] sirve de superviviente: es una pista real y fuera del medio de la cola que se rota.
        await _owner_execute(
            test_db_env, "UPDATE track SET merged_into_id = :b WHERE id = :a", {"a": t[2], "b": t[5]}
        )

        response = await _rotate_bulk(app, s, t[2])

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        order = [track for track, _ in sorted(after.items(), key=lambda kv: kv[1])]
        assert order[0] == t[2]
        assert await _eff_mismatches(test_db_env, s.bulk_id) == []
    finally:
        await services.dispose()


async def test_rotar_sin_fusion_se_comporta_como_siempre(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        s = await _seed_bulk(test_db_env, services, app, 5)
        t = s.tracks

        response = await _rotate_bulk(app, s, t[3])

        assert response.status_code == 200, response.text
        after = await _positions(test_db_env, s.bulk_id)
        assert [tr for tr, _ in sorted(after.items(), key=lambda kv: kv[1])][0] == t[3]
    finally:
        await services.dispose()
