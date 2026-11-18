"""S11b-1t (M24d-2): el preambulo del undo de artistas (0074) con la funcion REAL.

1. El `FOR UPDATE` del undo sobre `artist` hace esperar al ayudante `lock_live_artist_id` (S10b): sin el, un
   `UPDATE` pelado toma `FOR NO KEY UPDATE`, que no choca con `FOR KEY SHARE`, y la proteccion es nula.
2. Un merge de artista sin filas de diario se deshace: `merged_into_id` vuelve a NULL y `undone_at` queda puesto.
3. Con filas de diario, el recorrido devuelve la forma (hoy una referencia de proveedor). Mientras alguna tabla no
   tenia rama esto media el `case_not_found` del `CASE` sin `ELSE`; desde S11b-3 el `CASE` esta completo para
   `kind = 'artist'`, asi que mide el recorrido. Las guardas y sus mutaciones son de S11b-3t.
"""

from __future__ import annotations

import asyncio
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
from tests.integration.seed_merged_artist import insertar_referencia, sembrar
from tests.integration.test_catalog_merge_artists_lock import (  # noqa: F401  (par_vivo es fixture)
    _CALL_SQL,
    _INSERT_AUDIT_SQL,
    _PLAZO_ESPERA_S,
    par_vivo,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es fixture)
    _owner,
    _sqlstate,
    actor,
)
from tests.integration.test_musicbrainz_t7 import engine  # noqa: F401  (fixture del worker)

_SQLSTATE_CASE_NOT_FOUND = "20000"
_INSERT_UNDO_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, 'catalog.artist.merge_undone', 'succeeded', 'catalog_merge', "
    ":resource_id, 'user', :user_id, :session_id, CAST(:summary AS jsonb))"
)
_UNDO_SQL = text("SELECT public.catalog_undo_merge(CAST(:merge_id AS uuid))")


async def _fusionar(settings: Settings, actor_ids, absorbed: uuid.UUID, survivor: uuid.UUID) -> uuid.UUID:
    """Merge REAL de artistas, confirmado. Devuelve el `merge_id`."""
    user_id, session_id = actor_ids
    merge_id = uuid.uuid4()
    app_engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as connection:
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
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
            )
    finally:
        await app_engine.dispose()
    return merge_id


async def _escribir_auditoria_undo(connection, actor_ids, merge_id: uuid.UUID) -> None:
    user_id, session_id = actor_ids
    await connection.execute(
        _INSERT_UNDO_AUDIT_SQL,
        {
            "id": uuid.uuid4(),
            "resource_id": str(merge_id),
            "user_id": user_id,
            "session_id": session_id,
            "summary": json.dumps({"merge_id": str(merge_id)}),
        },
    )


async def _deshacer(settings: Settings, actor_ids, merge_id: uuid.UUID) -> None:
    app_engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as connection:
            await _escribir_auditoria_undo(connection, actor_ids, merge_id)
            await connection.execute(_UNDO_SQL, {"merge_id": str(merge_id)})
    finally:
        await app_engine.dispose()


@asynccontextmanager
async def _undo_en_vuelo(settings: Settings, actor_ids, merge_id: uuid.UUID):
    """Transaccion del undo REAL abierta (auditoria + llamada), sin confirmar; siempre se cierra con rollback."""
    app_engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.connect() as connection:
            transaccion = await connection.begin()
            try:
                await _escribir_auditoria_undo(connection, actor_ids, merge_id)
                await connection.execute(_UNDO_SQL, {"merge_id": str(merge_id)})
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


async def _artista(settings: Settings, artist_id: uuid.UUID) -> tuple:
    engine_owner = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine_owner.connect() as connection:
            row = (
                await connection.execute(text("SELECT merged_into_id FROM artist WHERE id = :id"), {"id": artist_id})
            ).one()
            return row
    finally:
        await engine_owner.dispose()


async def _duenno_de_la_referencia(settings: Settings, external_id: str):
    engine_owner = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine_owner.connect() as connection:
            return await connection.scalar(
                text("SELECT artist_id FROM artist_provider_ref WHERE provider = 'youtube_music' AND external_id = :e"),
                {"e": external_id},
            )
    finally:
        await engine_owner.dispose()


async def _undone_at(settings: Settings, merge_id: uuid.UUID):
    engine_owner = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine_owner.connect() as connection:
            return await connection.scalar(
                text("SELECT undone_at FROM catalog_merge WHERE id = :id"), {"id": merge_id}
            )
    finally:
        await engine_owner.dispose()


async def test_el_undo_real_hace_esperar_al_ayudante(test_db_env: Settings, engine, actor, par_vivo) -> None:
    a, b = par_vivo
    merge_id = await _fusionar(test_db_env, actor, a, b)
    async with _undo_en_vuelo(test_db_env, actor, merge_id):
        elapsed_a = await _espera_y_vence(engine, a)
        elapsed_b = await _espera_y_vence(engine, b)
    assert elapsed_a >= 1.5, f"no espero al undo sobre el absorbido: {elapsed_a:.2f}s"
    assert elapsed_b >= 1.5, f"no espero al undo sobre el superviviente: {elapsed_b:.2f}s"


async def test_undo_de_merge_de_artista_sin_diario(test_db_env: Settings, actor, par_vivo) -> None:
    a, b = par_vivo
    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert (await _artista(test_db_env, a))[0] == b
    assert await _undone_at(test_db_env, merge_id) is None

    await _deshacer(test_db_env, actor, merge_id)

    assert (await _artista(test_db_env, a))[0] is None
    assert await _undone_at(test_db_env, merge_id) is not None


async def test_undo_con_diario_devuelve_la_referencia_al_absorbido(
    test_db_env: Settings, actor, par_vivo
) -> None:
    # Sucesora de la prueba del limite de S11b-1. Mientras alguna tabla de artista no tenia rama en el `CASE`, esto
    # media que el undo levantaba `case_not_found`; desde S11b-3 el `CASE` esta completo, asi que lo que queda por
    # medir es que el diario se recorre de verdad y la forma vuelve. Las guardas y sus mutaciones son de S11b-3t.
    #
    # El canal es de `youtube_music` porque un MBID en los dos artistas lo rechazaria el paso 5 del merge (P0M11)
    # antes de llegar al diario.
    a, b = par_vivo
    canal = f"UC-{uuid.uuid4().hex[:16]}"

    async def referenciar(connection) -> None:
        await insertar_referencia(connection, a, canal)

    await sembrar(test_db_env, referenciar)
    try:
        merge_id = await _fusionar(test_db_env, actor, a, b)
        assert await _duenno_de_la_referencia(test_db_env, canal) == b

        await _deshacer(test_db_env, actor, merge_id)

        assert await _duenno_de_la_referencia(test_db_env, canal) == a
        assert (await _artista(test_db_env, a))[0] is None
        assert await _undone_at(test_db_env, merge_id) is not None
    finally:
        await _owner(
            test_db_env, "DELETE FROM artist_provider_ref WHERE artist_id IN (:a, :b)", {"a": a, "b": b}
        )
