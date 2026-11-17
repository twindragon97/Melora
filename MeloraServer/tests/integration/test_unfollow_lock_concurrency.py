"""S10b (M24d-2): el camino de «dejar de seguir» bloquea al artista vivo, probado con dos conexiones.

Una prueba secuencial no sirve aqui: `resolve_catalog_artists` ya resolvia al vivo antes de que
`unfollow_catalog_identity` tomara el bloqueo, asi que el borrado tocaba la fila correcta con o sin el. Solo la
concurrencia distingue «resolver» de «resolver con bloqueo».

La conexion A (propietario) retiene `FOR UPDATE` sobre el artista, que es lo que hara el merge (aun no existe). La
conexion B (`app_engine`, el rol de la API) llama al camino de borrado. La espera es en un solo sentido (A no pide nada) para que
venza con `55P03` y no con un `40P01` de deadlock.

Sin `lock_live_artist_id` en `unfollow_catalog_identity` los dos tests de espera se ponen rojos.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.interfaces.http.follow_identity import (
    unfollow_catalog_identity,
    unfollow_external_identity,
)
from melora.platform.config import Settings
from melora.platform.live_artist import ArtistsBusyError
from tests.integration.seed_merged_artist import sembrar, sembrar_forma_post_merge
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_musicbrainz_t7 import engine  # noqa: F401  (fixture)

# Plazo duro de las esperas: el tope es `lock_timeout` (2 s). Si una regresion lo perdiera, la conexion esperaria
# indefinidamente y la prueba se colgaria; con el plazo sale como fallo (`TimeoutError`).
_PLAZO_ESPERA_S = 10.0


@pytest.fixture
async def app_engine(test_db_env: Settings, engine):
    """Las rutas de follow corren con el rol de la API; `engine` (worker) solo aporta la preparacion."""
    app = create_app_engine(test_db_env)
    yield app
    await app.dispose()


async def _sembrar_seguido(settings: Settings) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Devuelve (usuario, artista vivo, canal) con el follow creado; el canal es unico por siembra."""
    user_id = uuid.uuid4()
    canal = "UC" + user_id.hex[:22]
    mundo = {}

    async def fill(connection) -> None:
        await connection.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :username, :email, 'U', "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'listener', 'active', now(), now(), "
                "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
            ),
            {"id": user_id, "username": f"unf-{user_id.hex[:8]}", "email": f"{user_id.hex[:8]}@example.test"},
        )
        mundo["par"] = await sembrar_forma_post_merge(connection, canal=canal, seguido_por=user_id)

    await sembrar(settings, fill)
    return user_id, mundo["par"].superviviente, canal


async def _sigue(settings: Settings, user_id: uuid.UUID, artista: uuid.UUID) -> bool:
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as connection:
            return bool(
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM followed_artist "
                        "WHERE user_id = :u AND artist_id = :a"
                    ),
                    {"u": user_id, "a": artista},
                )
            )
    finally:
        await owner.dispose()


async def _esperar_con_merge_en_curso(settings: Settings, engine, artista, accion) -> float:
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as retenedora:
            transaccion = await retenedora.begin()
            try:
                await retenedora.execute(
                    text("SELECT id FROM artist WHERE id = :id FOR UPDATE"), {"id": artista}
                )
                started = time.monotonic()
                async with engine.connect() as esperadora:
                    async with esperadora.begin():
                        with pytest.raises(ArtistsBusyError):
                            await asyncio.wait_for(accion(esperadora), timeout=_PLAZO_ESPERA_S)
                return time.monotonic() - started
            finally:
                await transaccion.rollback()
    finally:
        await owner.dispose()


async def test_unfollow_catalogo_espera_al_merge_y_no_borra(
    test_db_env: Settings, app_engine
) -> None:
    user_id, artista, _ = await _sembrar_seguido(test_db_env)
    elapsed = await _esperar_con_merge_en_curso(
        test_db_env,
        app_engine,
        artista,
        lambda conexion: unfollow_catalog_identity(conexion, user_id, artista),
    )
    assert elapsed >= 1.5, f"no espero al merge: {elapsed:.2f}s"
    assert await _sigue(test_db_env, user_id, artista)


async def test_unfollow_externo_espera_al_merge_y_no_borra(
    test_db_env: Settings, app_engine
) -> None:
    user_id, artista, canal = await _sembrar_seguido(test_db_env)
    elapsed = await _esperar_con_merge_en_curso(
        test_db_env,
        app_engine,
        artista,
        lambda conexion: unfollow_external_identity(conexion, user_id, canal),
    )
    assert elapsed >= 1.5, f"no espero al merge: {elapsed:.2f}s"
    assert await _sigue(test_db_env, user_id, artista)


async def test_unfollow_sin_merge_en_curso_borra_la_fila(test_db_env: Settings, app_engine) -> None:
    user_id, artista, _ = await _sembrar_seguido(test_db_env)
    assert await _sigue(test_db_env, user_id, artista)
    started = time.monotonic()
    async with app_engine.begin() as connection:
        await unfollow_catalog_identity(connection, user_id, artista)
    assert time.monotonic() - started < 1.0
    assert not await _sigue(test_db_env, user_id, artista)
