"""`GET /api/v1/albums/{album_id}` tiene que recordar la descarga propia
mientras sigue en vuelo, no solo cuando ya terminó (ADR-0011 §10.2, pasos 3
y 4; D-83).

Síntoma medido por el encargo: con un job `queued` en la base para una
pista, salir del álbum y volver a entrarlo hacía que la fila volviera a
proyectar `not_available` -- el servidor "olvidaba" la descarga propia en
cuanto cambiaba de pantalla, porque `_track_list_item_body` rellenaba
`own_active_job_phase` fijo en `None` (comentario de M6 §3.2, que decía "no
existe todavía la descarga (M13)" -- y para M13 sí existe).

Dos pruebas, las dos necesarias juntas (ninguna por separado demuestra
D-83, mismo criterio que `test_acquisition_read_own_download_ownership.py`):

1. El usuario que pidió la descarga ve la fila `queued` -- el síntoma que
   se corrige.
2. Otro usuario, sin relación con ese job, ve la misma fila `not_available`
   -- el aislamiento que D-83 exige y que una consulta sin filtrar por
   `user_id` rompería en silencio.

El mismo hueco existe para el paso 4 de la escalera
(`own_last_attempt_failed`, alimentado por
`acquisition/store.py::find_own_previous_failures`): tenía prueba unitaria
de que la escalera lo usa bien (`tests/unit/test_track_row.py`), pero
ninguna de que la ruta lo rellene. Dos pruebas más, mismo criterio D-83
aplicado a un intento fallido en vez de a uno en vuelo:

3. El usuario con un job `failed` y un solicitante propio vivo ve la fila
   `failed`.
4. El mismo job, pedido por otro usuario, ve `not_available` -- un fallo
   ajeno no se puede deducir desde la fila, igual que una descarga ajena.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

pytestmark = pytest.mark.asyncio

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"

#: Mismas tablas que `test_catalog_routes.py` y `test_acquisition_*`: la
#: proyección de catálogo depende de ambas y hay que dejar las dos limpias
#: para la próxima prueba.
_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _limpiar_usuarios_de_prueba(settings: Settings) -> None:
    # El login de la prueba deja filas en `audit_event` (FK sin cascada hacia
    # `app_user`, mismo obstáculo que ya documenta
    # `test_reauth_and_audit_retention.py`): hay que vaciarla antes de poder
    # borrar las cuentas.
    await _owner_execute(settings, "TRUNCATE audit_event")
    await _owner_execute(
        settings, "DELETE FROM app_user WHERE username LIKE 'catalogo-descarga-%'"
    )


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _limpiar_usuarios_de_prueba(test_db_env)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _limpiar_usuarios_de_prueba(test_db_env)


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta(settings: Settings, *, sufijo: str) -> tuple[NewUser, uuid.UUID]:
    nombre = f"catalogo-descarga-{sufijo}-{uuid.uuid4().hex[:8]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    user_id = await create_user(settings, nueva, TEST_KEYRING)
    return nueva, user_id


async def _entrar(client: httpx.AsyncClient, cuenta: NewUser) -> str:
    respuesta = await client.post(
        _LOGIN_PATH,
        json={"username": cuenta.username, "password": _PASSWORD, "remember_device": False},
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return respuesta.json()["access_token"]


def _cabecera(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- Semilla mínima: un artista, un álbum, una pista -------------------------


async def _insert_artist(connection: AsyncConnection) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:id, 'Artista', 'artista', 1, :now)"
        ),
        {"id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def _insert_album(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, 'Álbum', 'album', :artist_id, :release_date, 'album', "
            "'standard', NULL, 1, :now)"
        ),
        {
            "id": album_id,
            "artist_id": artist_id,
            "release_date": date(2021, 6, 1),
            "now": datetime.now(timezone.utc),
        },
    )
    return album_id


async def _insert_track(
    connection: AsyncConnection, artist_id: uuid.UUID, *, variant_key: str
) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, 'Pista', 'pista', :artist_id, 200000, NULL, "
            "'original', 'explicit', '', NULL, true, :variant_key, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "artist_id": artist_id,
            "variant_key": variant_key,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def _link_album_track(
    connection: AsyncConnection, album_id: uuid.UUID, track_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:album_id, :track_id, 1, 1)"
        ),
        {"album_id": album_id, "track_id": track_id},
    )


async def _link_track_artist(
    connection: AsyncConnection, track_id: uuid.UUID, artist_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:track_id, :artist_id, 'primary', 0)"
        ),
        {"track_id": track_id, "artist_id": artist_id},
    )


async def _seed_album_con_una_pista(test_db_env: Settings) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Un artista, un álbum y una pista dentro. Devuelve `(album_id, track_id,
    variant_key)` -- el `variant_key` hace falta para sembrar el job con el
    mismo valor que `track_variant_key` leería en producción.
    """
    variant_key = uuid.uuid4().hex
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                album_id = await _insert_album(connection, artist_id)
                track_id = await _insert_track(connection, artist_id, variant_key=variant_key)
                await _link_album_track(connection, album_id, track_id)
                await _link_track_artist(connection, track_id, artist_id)
    finally:
        await engine.dispose()
    return album_id, track_id, variant_key


async def _insert_queued_job(
    test_db_env: Settings,
    *,
    track_id: uuid.UUID,
    variant_key: str,
    requester_user_id: uuid.UUID,
) -> uuid.UUID:
    """Un `acquisition_job` `queued` con un único solicitante vivo (`active`).

    Mismo estado que deja `create_job_if_absent` para una admisión nueva
    (`acquisition/store.py:_CREATE_JOB_SQL`) -- es el caso real del síntoma:
    "paré el worker, pedí una descarga" dejaba exactamente un job así.
    """
    job_id = uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, created_at, first_eligible_at) "
                    "VALUES (:id, :track_id, :variant_key, 'queued', :now, :now)"
                ),
                {
                    "id": job_id,
                    "track_id": track_id,
                    "variant_key": variant_key,
                    "now": datetime.now(timezone.utc),
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "user_id": requester_user_id},
            )
    finally:
        await engine.dispose()
    return job_id


async def _insert_failed_job(
    test_db_env: Settings,
    *,
    track_id: uuid.UUID,
    variant_key: str,
    requester_user_id: uuid.UUID,
    requester_state: str = "active",
) -> uuid.UUID:
    """Un `acquisition_job` `failed`, con un solicitante para `requester_user_id`.

    Sin `resulting_asset_id`: a diferencia de `available`,
    `ck_acquisition_job_available_needs_asset` no exige nada para `failed`,
    así que no hace falta sembrar `audio_asset` (mismo atajo que ya usa
    `test_acquisition_withdraw_sql.py::_insert_job`).

    `requester_state` por defecto `'active'` para el caso que importa
    (`find_own_previous_failures` exige `jr.state <> 'cancelled'`); un valor
    `'cancelled'` existe para la prueba de retirada, que demuestra la otra
    mitad de esa misma condición.
    """
    job_id = uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, created_at, first_eligible_at, "
                    " terminal_at) "
                    "VALUES (:id, :track_id, :variant_key, 'failed', :now, :now, :now)"
                ),
                {
                    "id": job_id,
                    "track_id": track_id,
                    "variant_key": variant_key,
                    "now": datetime.now(timezone.utc),
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', :state)"
                ),
                {
                    "id": uuid.uuid4(),
                    "job_id": job_id,
                    "user_id": requester_user_id,
                    "state": requester_state,
                },
            )
    finally:
        await engine.dispose()
    return job_id


# --- Las pruebas ----------------------------------------------------------


async def test_quien_pidio_la_descarga_ve_la_fila_queued_y_otro_usuario_no(
    test_db_env: Settings,
) -> None:
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)

    cuenta_solicitante, user_id_solicitante = await _cuenta(test_db_env, sufijo="solicitante")
    cuenta_ajena, _user_id_ajena = await _cuenta(test_db_env, sufijo="ajena")

    await _insert_queued_job(
        test_db_env,
        track_id=track_id,
        variant_key=variant_key,
        requester_user_id=user_id_solicitante,
    )

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token_solicitante = await _entrar(client, cuenta_solicitante)
        respuesta_solicitante = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token_solicitante)
        )

        token_ajena = await _entrar(client, cuenta_ajena)
        respuesta_ajena = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token_ajena)
        )

    assert respuesta_solicitante.status_code == 200
    cuerpo_solicitante = respuesta_solicitante.json()
    item_solicitante = cuerpo_solicitante["items"][0]
    assert item_solicitante["availability"] == "queued", (
        "El usuario que pidió la descarga tiene que ver su job `queued` "
        f"reflejado en la fila; vio {item_solicitante['availability']!r}"
    )
    assert cuerpo_solicitante["download_summary"]["queued"] == 1
    assert cuerpo_solicitante["download_summary"]["total"] == 1

    assert respuesta_ajena.status_code == 200
    cuerpo_ajena = respuesta_ajena.json()
    item_ajena = cuerpo_ajena["items"][0]
    assert item_ajena["availability"] == "not_available", (
        "D-83: un usuario sin relación con el job no puede deducir, por la "
        f"fila, que otro lo está descargando; vio {item_ajena['availability']!r}"
    )
    assert cuerpo_ajena["download_summary"]["queued"] == 0
    assert cuerpo_ajena["download_summary"]["total"] == 1


async def test_quien_tuvo_un_intento_fallido_ve_la_fila_failed_y_otro_usuario_no(
    test_db_env: Settings,
) -> None:
    """Paso 4 de la escalera (`own_last_attempt_failed`), el hermano de la
    prueba anterior para un job que ya terminó en error en vez de uno en
    vuelo. Mismas dos mitades y mismo motivo (D-83): sin la segunda, un
    `find_own_previous_failures` sin filtrar por `user_id` pasaría la
    prueba igual.
    """
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)

    cuenta_solicitante, user_id_solicitante = await _cuenta(test_db_env, sufijo="fallo-propio")
    cuenta_ajena, _user_id_ajena = await _cuenta(test_db_env, sufijo="fallo-ajeno")

    await _insert_failed_job(
        test_db_env,
        track_id=track_id,
        variant_key=variant_key,
        requester_user_id=user_id_solicitante,
    )

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token_solicitante = await _entrar(client, cuenta_solicitante)
        respuesta_solicitante = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token_solicitante)
        )

        token_ajena = await _entrar(client, cuenta_ajena)
        respuesta_ajena = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token_ajena)
        )

    assert respuesta_solicitante.status_code == 200
    cuerpo_solicitante = respuesta_solicitante.json()
    item_solicitante = cuerpo_solicitante["items"][0]
    assert item_solicitante["availability"] == "failed", (
        "Quien tuvo un intento propio fallido, sin solicitud activa, tiene "
        f"que ver `failed`; vio {item_solicitante['availability']!r}"
    )
    assert cuerpo_solicitante["download_summary"]["failed"] == 1
    assert cuerpo_solicitante["download_summary"]["total"] == 1

    assert respuesta_ajena.status_code == 200
    cuerpo_ajena = respuesta_ajena.json()
    item_ajena = cuerpo_ajena["items"][0]
    assert item_ajena["availability"] == "not_available", (
        "D-83: un fallo ajeno no se puede deducir desde la fila, igual que "
        f"no se puede deducir una descarga ajena; vio {item_ajena['availability']!r}"
    )
    assert cuerpo_ajena["download_summary"]["failed"] == 0
    assert cuerpo_ajena["download_summary"]["total"] == 1


async def test_retirar_la_solicitud_fallida_limpia_el_failed(
    test_db_env: Settings,
) -> None:
    """`find_own_previous_failures` excluye `jr.state = 'cancelled'` (regla
    del §8: cancelar es "ya no me interesa"). Sembrar el requester
    directamente en `cancelled` -- en vez de pasar por el endpoint de
    retirada, que es ruta ya probada en otro sitio -- aísla justo esa
    cláusula del filtro SQL.
    """
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)

    cuenta_solicitante, user_id_solicitante = await _cuenta(test_db_env, sufijo="fallo-retirado")

    await _insert_failed_job(
        test_db_env,
        track_id=track_id,
        variant_key=variant_key,
        requester_user_id=user_id_solicitante,
        requester_state="cancelled",
    )

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token_solicitante = await _entrar(client, cuenta_solicitante)
        respuesta = await client.get(
            f"/api/v1/albums/{album_id}", headers=_cabecera(token_solicitante)
        )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    item = cuerpo["items"][0]
    assert item["availability"] == "not_available", (
        "Un fallo cuya solicitud propia ya se retiró no debe seguir "
        f"proyectándose como `failed`; vio {item['availability']!r}"
    )
    assert cuerpo["download_summary"]["failed"] == 0
    assert cuerpo["download_summary"]["total"] == 1
