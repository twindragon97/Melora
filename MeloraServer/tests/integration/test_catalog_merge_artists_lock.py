"""S11a-1t (M24d-2): el bloqueo de `catalog_merge_artists` (0074) se ejerce con la funcion REAL.

`test_live_artist_lock_concurrency.py` simula el merge con un `FOR UPDATE` escrito a mano, asi que seguiria verde con
un 0074 defectuoso. Aqui la transaccion del merge es la llamada real a la funcion (con `melora_app`, con su
auditoria), dejada abierta; y la espera es el ayudante `lock_live_artist_id` desde el rol del worker.

Sin el `FOR UPDATE` explicito del paso 2 de 0074 (un `UPDATE` pelado toma `FOR NO KEY UPDATE`, que no choca con
`FOR KEY SHARE`) `test_el_merge_real_hace_esperar_al_ayudante` se pone roja.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings
from melora.platform.live_artist import ArtistsBusyError, lock_live_artist_id
from tests.integration.seed_merged_artist import insertar_artista, sembrar
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es fixture)
    _owner,
    _sqlstate,
    actor,
)
from tests.integration.test_musicbrainz_t7 import engine  # noqa: F401  (fixture del worker)

SQLSTATE_MBID_CONFLICT = importlib.import_module(
    "melora.migrations.versions.0074_catalog_merge_artists"
).SQLSTATE_MBID_CONFLICT

_MARK = "m24d-s11a-1t"
# Plazo duro: el tope es `lock_timeout` (2 s). Si una regresion lo perdiera, la espera seria indefinida y la prueba
# se colgaria; con el plazo sale como fallo (`TimeoutError`).
_PLAZO_ESPERA_S = 10.0

_INSERT_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, 'catalog.artist.merged', 'succeeded', 'artist', "
    ":resource_id, 'user', :user_id, :session_id, CAST(:summary AS jsonb))"
)
_CALL_SQL = text(
    "SELECT merge_id FROM public.catalog_merge_artists("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)


@pytest.fixture
async def par_vivo(test_db_env: Settings, actor):  # noqa: F811
    """Dos artistas vivos (A, B) y limpieza de lo sembrado. `actor` ya limpia auditoria y merges."""
    mundo = {}

    async def fill(connection) -> None:
        mundo["a"] = await insertar_artista(connection, _MARK)
        mundo["b"] = await insertar_artista(connection, _MARK)

    await sembrar(test_db_env, fill)
    yield mundo["a"], mundo["b"]
    await _owner(
        test_db_env,
        f"DELETE FROM artist_provider_ref WHERE artist_id IN (SELECT id FROM artist WHERE name = '{_MARK}')",
        {},
    )
    await _owner(test_db_env, f"DELETE FROM artist WHERE name = '{_MARK}'", {})


@asynccontextmanager
async def _merge_en_vuelo(settings: Settings, actor_ids, absorbed: uuid.UUID, survivor: uuid.UUID):
    """Transaccion del merge REAL abierta (auditoria + llamada), sin confirmar; siempre se cierra con rollback."""
    user_id, session_id = actor_ids
    merge_id = uuid.uuid4()
    app_engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.connect() as connection:
            transaccion = await connection.begin()
            try:
                await connection.execute(
                    _INSERT_AUDIT_SQL,
                    {
                        "id": uuid.uuid4(),
                        "resource_id": str(absorbed),
                        "user_id": user_id,
                        "session_id": session_id,
                        "summary": json.dumps({"merge_id": str(merge_id)}),
                    },
                )
                await connection.execute(
                    _CALL_SQL,
                    {
                        "merge_id": str(merge_id),
                        "absorbed": str(absorbed),
                        "survivor": str(survivor),
                        "reason": None,
                    },
                )
                yield connection
            finally:
                await transaccion.rollback()
    finally:
        await app_engine.dispose()


async def _espera_y_vence(worker_engine, artist_id: uuid.UUID) -> float:
    started = time.monotonic()
    async with worker_engine.connect() as esperadora:
        async with esperadora.begin():
            with pytest.raises(ArtistsBusyError):
                await asyncio.wait_for(lock_live_artist_id(esperadora, artist_id), timeout=_PLAZO_ESPERA_S)
    return time.monotonic() - started


async def test_el_merge_real_hace_esperar_al_ayudante(test_db_env: Settings, engine, actor, par_vivo) -> None:
    a, b = par_vivo
    async with _merge_en_vuelo(test_db_env, actor, a, b):
        elapsed_a = await _espera_y_vence(engine, a)
        elapsed_b = await _espera_y_vence(engine, b)
    assert elapsed_a >= 1.5, f"no espero al merge sobre el absorbido: {elapsed_a:.2f}s"
    assert elapsed_b >= 1.5, f"no espero al merge sobre el superviviente: {elapsed_b:.2f}s"


async def test_sin_merge_en_vuelo_el_ayudante_resuelve(test_db_env: Settings, engine, par_vivo) -> None:
    a, b = par_vivo
    started = time.monotonic()
    async with engine.begin() as connection:
        assert await asyncio.wait_for(lock_live_artist_id(connection, a), timeout=_PLAZO_ESPERA_S) == a
        assert await asyncio.wait_for(lock_live_artist_id(connection, b), timeout=_PLAZO_ESPERA_S) == b
    assert time.monotonic() - started < 1.0


async def test_el_rechazo_por_mbid_no_deja_bloqueos(test_db_env: Settings, engine, actor, par_vivo) -> None:
    a, b = par_vivo

    async def mbids(connection) -> None:
        for artist_id in (a, b):
            await connection.execute(
                text(
                    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                    "VALUES (:a, 'musicbrainz', :m, 'provider_declared')"
                ),
                {"a": artist_id, "m": str(uuid.uuid4())},
            )

    await sembrar(test_db_env, mbids)

    with pytest.raises(DBAPIError) as caught:
        async with _merge_en_vuelo(test_db_env, actor, a, b):
            pytest.fail("la funcion debia rechazar por MBID")
    assert _sqlstate(caught.value) == SQLSTATE_MBID_CONFLICT, str(caught.value)

    # El `finally` de `_merge_en_vuelo` ya hizo rollback: nada retenido, el ayudante no espera.
    started = time.monotonic()
    async with engine.begin() as connection:
        assert await asyncio.wait_for(lock_live_artist_id(connection, a), timeout=_PLAZO_ESPERA_S) == a
    assert time.monotonic() - started < 1.0
