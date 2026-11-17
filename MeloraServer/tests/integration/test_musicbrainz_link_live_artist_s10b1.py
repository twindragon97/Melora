"""S10b-1 (M24d-2): el escritor 1 (enlace del MBID) escribe sobre el artista **vivo**.

El canal sigue colgado del absorbido (la forma anterior a 0074, la que deja la carrera); el MBID debe acabar en el
superviviente, no en el absorbido, o el deshacer de la fusion chocaria con `ux_artist_provider_ref_one_mbid`.
"""

from __future__ import annotations

from melora.data.advisory_lock import try_acquire_musicbrainz_consumer_lock  # noqa: F401
from melora.platform.config import Settings
from melora.platform.live_artist import lock_live_artist_id
from melora.worker.musicbrainz_resolution import LinkOutcome, resolve_next_lookup
from tests.integration.seed_merged_artist import (
    insertar_referencia,
    sembrar,
    sembrar_forma_post_merge,
)
from tests.integration.test_external_artists_t4 import _channel, _ref
from tests.integration.test_musicbrainz_t7 import (  # noqa: F401  (fixtures)
    _MBID,
    _lookup,
    _mbid_refs,
    _migrated,
    _resolved,
    engine,
)


async def _mundo(settings: Settings):
    mundo = {}

    async def fill(connection) -> None:
        par = await sembrar_forma_post_merge(connection)
        await insertar_referencia(connection, par.absorbido, _channel("c"))
        mundo["par"] = par

    await sembrar(settings, fill)
    await _lookup(settings, _channel("c"))
    return mundo["par"]


async def test_el_ayudante_devuelve_el_superviviente(test_db_env: Settings, engine) -> None:
    par = await _mundo(test_db_env)
    async with engine.begin() as connection:
        assert await lock_live_artist_id(connection, par.absorbido) == par.superviviente
        assert await lock_live_artist_id(connection, par.superviviente) == par.superviviente


async def test_el_mbid_se_inserta_sobre_el_superviviente(test_db_env: Settings, engine) -> None:
    par = await _mundo(test_db_env)

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.LINKED
    assert [(ref[0], ref[1]) for ref in await _mbid_refs(test_db_env)] == [(par.superviviente, _MBID)]


async def test_mbid_ya_puesto_en_el_absorbido_es_ya_enlazado_y_no_conflicto(
    test_db_env: Settings, engine
) -> None:
    par = await _mundo(test_db_env)
    await _ref(test_db_env, par.absorbido, "musicbrainz", _MBID)

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.ALREADY_LINKED
