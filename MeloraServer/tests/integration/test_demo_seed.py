"""`melora seed --demo-catalog` / `--reset-demo-catalog` contra PostgreSQL real
(M6 §7 paso 6, m6-catalog.md §5, `implementation-plan.md` §8).

Cubre las cuatro guardas y las cinco propiedades exigidas, más las garantías
de contenido de m6-catalog.md §5.3 y el acuerdo con los endpoints de
navegación (M6 §4). Sigue el mismo estilo que `test_catalog_schema.py` y
`test_catalog_routes.py`: inserciones directas con `melora_owner`, cliente
HTTP real para la parte de endpoints.
"""

from __future__ import annotations

import argparse
import dataclasses
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.demo_seed import (
    ARTIST_MIDNIGHT_FERRIS,
    BATCH_ID,
    TRACK_HALCYON_DRIFT,
    TRACK_IRON_HALO_CLEAN,
    TRACK_IRON_HALO_EXPLICIT,
    TRACK_SALT_LANTERN_TITLE,
    ALBUM_GLASS_ORBIT,
    DemoSeedNotAllowedError,
    ResetWouldTouchForeignRowsError as DemoSeedResetWouldTouchForeignRowsError,
    NonDemoCatalogRowsExistError,
    reset_demo_catalog,
    seed_demo_catalog,
)
from melora.data.migrate import apply_migrations
from melora.entrypoints.cli import _seed
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Environment, Settings, parse_environment
from tests.support.subject_digest import TEST_KEYRING

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"

_SEED_ARGS = argparse.Namespace(demo_catalog=True, reset_demo_catalog=False)


@pytest.fixture
def dev_env(test_db_env: Settings) -> Settings:
    """El `Settings` del fixture de test, pero declarando **desarrollo**.

    El fixture normal trae `environment=PRODUCTION`, porque ese es el valor
    por defecto del propio `Settings` (la guarda de M6 §5.1: lo que no sea
    exactamente `development` no siembra). Una prueba que quiera sembrar tiene
    que declararlo igual que un operador, y eso es justamente lo que se quiere:
    la primera versión de estas pruebas llamaba a `seed_demo_catalog` con el
    fixture de producción y sembraba sin protestar, porque la única guarda
    estaba en la CLI.
    """
    return dataclasses.replace(test_db_env, environment=Environment.DEVELOPMENT)


@pytest.fixture
def prod_env(test_db_env: Settings) -> Settings:
    """El `Settings` del fixture de test, pero declarando **producción**.

    Explícito, y no "el fixture tal cual", porque `test_db_env` hereda el
    entorno declarado de la máquina: `load_settings()` lee el `.env` real. Este
    fichero tenía una prueba que afirmaba `test_db_env.is_development is False`
    y pasaba **solo mientras ese `.env` no tuviera `MELORA_ENVIRONMENT`**. En
    cuanto el owner añadió la línea para poder probar M6, la afirmación se
    invirtió y la prueba se puso roja (2026-09-30).

    Una prueba no puede depender de cómo esté configurada la máquina donde
    corre. Las dos direcciones se fuerzan aquí, y ninguna se hereda.
    """
    return dataclasses.replace(test_db_env, environment=Environment.PRODUCTION)


async def _truncate_catalog_tables(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
                        "match_candidate, match_resolution, demo_catalog_row, "
                        "track_recording, track_asset, audio_asset, "
                        "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
                    )
                )
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _truncate_catalog_tables(test_db_env)
    yield
    await _truncate_catalog_tables(test_db_env)


async def _count(settings: Settings, sql: str) -> int:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text(sql))).scalar_one()
    finally:
        await engine.dispose()


async def _catalog_row_counts(settings: Settings) -> dict[str, int]:
    return {
        "artist": await _count(settings, "SELECT count(*) FROM artist"),
        "album": await _count(settings, "SELECT count(*) FROM album"),
        "track": await _count(settings, "SELECT count(*) FROM track"),
        "album_track": await _count(settings, "SELECT count(*) FROM album_track"),
        "track_artist": await _count(settings, "SELECT count(*) FROM track_artist"),
        "demo_catalog_row": await _count(settings, "SELECT count(*) FROM demo_catalog_row"),
        "audio_asset": await _count(settings, "SELECT count(*) FROM audio_asset"),
        "track_asset": await _count(settings, "SELECT count(*) FROM track_asset"),
    }


_DUMP_QUERIES: dict[str, str] = {
    "artist": (
        "SELECT id, name, name_normalized, disambiguation, normalizer_version, created_at "
        "FROM artist ORDER BY id"
    ),
    "album": (
        "SELECT id, title, title_normalized, primary_artist_id, release_date, release_type, "
        "edition, total_tracks, normalizer_version, created_at FROM album ORDER BY id"
    ),
    "track": (
        "SELECT id, title, title_normalized, primary_artist_id, duration_ms_canonical, isrc, "
        "version_type, explicitness, version_label, remaster_year, is_official_audio, "
        "variant_key, normalizer_version, merged_into_id, created_at FROM track ORDER BY id"
    ),
    "album_track": "SELECT album_id, track_id, disc_no, track_no FROM album_track ORDER BY album_id, track_id",
    "track_artist": (
        "SELECT track_id, artist_id, role, position FROM track_artist "
        "ORDER BY track_id, artist_id, role"
    ),
    "demo_catalog_row": (
        "SELECT entity_type, entity_id, batch_id, created_at FROM demo_catalog_row "
        "ORDER BY entity_type, entity_id"
    ),
}


async def _dump_catalog(settings: Settings) -> dict[str, list[dict]]:
    """Volcado completo y ordenado de las seis tablas de catálogo."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return {
                name: [
                    dict(row) for row in (await connection.execute(text(sql))).mappings().all()
                ]
                for name, sql in _DUMP_QUERIES.items()
            }
    finally:
        await engine.dispose()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta_y_token(settings: Settings, client: httpx.AsyncClient) -> str:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    cuenta = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    await create_user(settings, cuenta, TEST_KEYRING)
    respuesta = await client.post(
        _LOGIN_PATH,
        json={"username": cuenta.username, "password": _PASSWORD, "remember_device": False},
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return respuesta.json()["access_token"]


async def _insert_fila_de_catalogo_no_demo(connection: AsyncConnection) -> uuid.UUID:
    """Una fila de `artist` real, sin marca en `demo_catalog_row` (guarda 2)."""
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, 'Artista Real', 'artista real', NULL, 1, :now)"
        ),
        {"id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return artist_id


# --- Guarda 1: entorno --------------------------------------------------


@pytest.mark.parametrize("raw_environment", [None, "Development"])
async def test_guarda_de_entorno_en_tiempo_de_ejecucion_no_escribe_nada(
    test_db_env: Settings, raw_environment: str | None
) -> None:
    """`_seed` es la guarda **real** (M6 §5.1 guarda 1): se llama aquí
    directamente, sin pasar por `_build_parser`, para probar que ella sola
    -- sin ayuda del registro condicional del parser -- basta para negarse.
    `raw_environment=None` cubre un `.env` sin la variable; `"Development"`
    cubre la errata de mayúscula, y las dos resuelven a `PRODUCTION`
    (`parse_environment`).
    """
    settings = dataclasses.replace(
        test_db_env, environment=parse_environment(raw_environment)
    )
    assert settings.is_development is False

    exit_code = _seed(settings, _SEED_ARGS)

    assert exit_code != 0
    counts = await _catalog_row_counts(test_db_env)
    assert counts == {key: 0 for key in counts}


# --- Guarda 2: contenido -------------------------------------------------


async def test_guarda_de_contenido_rechaza_catalogo_no_marcado(test_db_env: Settings, dev_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_fila_de_catalogo_no_demo(connection)
    finally:
        await engine.dispose()

    with pytest.raises(NonDemoCatalogRowsExistError):
        await seed_demo_catalog(dev_env)

    # La fila real sigue ahí, sin tocar, y no se sembró nada del lote demo.
    counts = await _catalog_row_counts(test_db_env)
    assert counts["artist"] == 1
    assert counts["album"] == 0
    assert counts["track"] == 0
    assert counts["demo_catalog_row"] == 0

    existe = await _count(
        test_db_env, f"SELECT count(*) FROM artist WHERE id = '{artist_id}'"
    )
    assert existe == 1


# --- Marcado ---------------------------------------------------------------


async def test_toda_fila_sembrada_tiene_su_marca_y_los_recuentos_coinciden(
    test_db_env: Settings, dev_env: Settings
) -> None:
    await seed_demo_catalog(dev_env)

    counts = await _catalog_row_counts(test_db_env)
    assert counts["artist"] == 4
    assert counts["album"] == 7
    assert counts["track"] == 45

    for entity_type, expected in (("artist", 4), ("album", 7), ("track", 45)):
        marked = await _count(
            test_db_env,
            f"SELECT count(*) FROM demo_catalog_row WHERE entity_type = '{entity_type}' "
            f"AND batch_id = '{BATCH_ID}'",
        )
        assert marked == expected

        # Las dos direcciones: cada fila marcada corresponde a una fila real
        # de esa tabla, y viceversa (ya comprobado arriba).
        unmatched = await _count(
            test_db_env,
            f"SELECT count(*) FROM demo_catalog_row d WHERE d.entity_type = '{entity_type}' "
            f"AND NOT EXISTS (SELECT 1 FROM {entity_type} t WHERE t.id = d.entity_id)",
        )
        assert unmatched == 0


# --- Idempotente -------------------------------------------------------


async def test_idempotente_sembrar_dos_veces_no_cambia_nada(test_db_env: Settings, dev_env: Settings) -> None:
    await seed_demo_catalog(dev_env)
    primer_volcado = await _dump_catalog(test_db_env)

    await seed_demo_catalog(dev_env)
    segundo_volcado = await _dump_catalog(test_db_env)

    assert primer_volcado == segundo_volcado


# --- Determinista --------------------------------------------------------


async def test_determinista_sembrar_en_dos_bases_limpias_produce_el_mismo_volcado(
    test_db_env: Settings, dev_env: Settings
) -> None:
    """"Dos bases limpias" con una sola base de pruebas disponible: se siembra,
    se vuelca, se retira exactamente el lote (`reset_demo_catalog`, que deja
    la base tan limpia como al principio) y se vuelve a sembrar. Dos
    ejecuciones desde cero tienen que producir volcados byte-idénticos --
    ids fijos, sin `now()` -- que es la propiedad que importa, con
    independencia de si las dos ejecuciones comparten proceso de PostgreSQL.
    """
    await seed_demo_catalog(dev_env)
    primer_volcado = await _dump_catalog(test_db_env)

    # El reset aquí es solo para vaciar entre los dos volcados.
    await reset_demo_catalog(dev_env)
    assert await _catalog_row_counts(test_db_env) == {
        key: 0 for key in await _catalog_row_counts(test_db_env)
    }

    await seed_demo_catalog(dev_env)
    segundo_volcado = await _dump_catalog(test_db_env)

    assert primer_volcado == segundo_volcado


# --- Reversible ------------------------------------------------------------


async def test_reversible_sembrar_y_resetear_no_deja_ninguna_fila(
    test_db_env: Settings, dev_env: Settings
) -> None:
    await seed_demo_catalog(dev_env)
    await reset_demo_catalog(test_db_env)

    counts = await _catalog_row_counts(test_db_env)
    assert counts == {key: 0 for key in counts}


# --- Garantías de contenido (m6-catalog.md §5.3) --------------------------


async def test_garantias_de_contenido(test_db_env: Settings, dev_env: Settings) -> None:
    await seed_demo_catalog(dev_env)

    apariciones_pista_compartida = await _count(
        test_db_env,
        f"SELECT count(*) FROM album_track WHERE track_id = '{TRACK_HALCYON_DRIFT}'",
    )
    assert apariciones_pista_compartida == 2

    featured = await _count(
        test_db_env,
        f"SELECT count(*) FROM track_artist WHERE track_id = '{TRACK_SALT_LANTERN_TITLE}' "
        f"AND artist_id = '{ARTIST_MIDNIGHT_FERRIS}' AND role = 'featured'",
    )
    assert featured == 1

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            claves = (
                await connection.execute(
                    text(
                        "SELECT id, variant_key FROM track WHERE id IN "
                        f"('{TRACK_IRON_HALO_EXPLICIT}', '{TRACK_IRON_HALO_CLEAN}')"
                    )
                )
            ).mappings().all()
    finally:
        await engine.dispose()
    variant_keys = {str(row["id"]): row["variant_key"] for row in claves}
    assert variant_keys[str(TRACK_IRON_HALO_EXPLICIT)] != variant_keys[str(TRACK_IRON_HALO_CLEAN)]

    counts = await _catalog_row_counts(test_db_env)
    assert counts["audio_asset"] == 0
    assert counts["track_asset"] == 0


# --- Acuerdo con los endpoints de navegación (M6 §4) ------------------------


async def test_endpoint_de_album_coincide_con_lo_que_sembro_la_semilla(
    test_db_env: Settings, dev_env: Settings
) -> None:
    await seed_demo_catalog(dev_env)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _cuenta_y_token(test_db_env, client)
        respuesta = await client.get(
            f"/api/v1/albums/{ALBUM_GLASS_ORBIT}",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["items"], "Glass Orbit tiene que traer sus 8 pistas"
    for item in cuerpo["items"]:
        assert item["availability"] == "not_available"
        assert item["track"]["availability"] == "metadata_only"


async def test_la_semilla_se_niega_aunque_no_se_pase_por_la_cli(
    test_db_env: Settings, prod_env: Settings
) -> None:
    """La guarda de entorno también protege la **escritura**, no solo el comando.

    Esta es la prueba del agujero que existía de verdad. La guarda 1 vivía solo
    en `entrypoints/cli.py:_seed`, así que cualquiera que llamase a
    `seed_demo_catalog` directamente sembraba sin que nada se lo impidiera --
    y no era hipotético: siete de las nueve pruebas de este mismo fichero lo
    hacían con el `Settings` del fixture, cuyo `environment` es `PRODUCTION`
    por defecto, y sembraban sin protestar.

    `prod_env` a propósito, **no** `dev_env`: se llama con un entorno que no es
    desarrollo, sin pasar por el parser ni por `_seed`, y no debe escribir una
    sola fila. Y `prod_env` fuerza el valor en vez de dar por hecho que el
    fixture lo trae -- ver su docstring: dar por hecho que la máquina declara
    producción es lo que puso esta prueba en rojo el día que el owner configuró
    la suya.
    """
    assert prod_env.is_development is False

    with pytest.raises(DemoSeedNotAllowedError):
        await seed_demo_catalog(prod_env)

    counts = await _catalog_row_counts(test_db_env)
    assert all(count == 0 for count in counts.values()), counts


async def test_el_reset_si_funciona_fuera_de_desarrollo(
    test_db_env: Settings, dev_env: Settings, prod_env: Settings
) -> None:
    """El reverso deliberado: limpiar **no** lleva la guarda de entorno.

    `--reset-demo-catalog` solo borra filas marcadas como demo. Negarse a
    limpiar en un entorno que no es desarrollo dejaría a quien ya tuviera
    datos de ejemplo dentro sin ninguna forma soportada de quitarlos, que es
    peor que el problema que la guarda evita. Prohibir escribir y prohibir
    limpiar no son la misma decisión.
    """
    await seed_demo_catalog(dev_env)
    assert (await _catalog_row_counts(test_db_env))["track"] > 0

    # Entorno **forzado** a producción, no el que traiga la máquina: es la 
    # afirmación de la prueba, no una consecuencia de cómo esté el `.env`.
    await reset_demo_catalog(prod_env)

    counts = await _catalog_row_counts(test_db_env)
    assert all(count == 0 for count in counts.values()), counts


async def test_sembrar_dos_veces_informa_de_que_no_escribio_nada(
    test_db_env: Settings, dev_env: Settings
) -> None:
    """La segunda ejecución no escribe nada, y lo dice (revisión de M6, R4).

    El resumen imprimía `len(_TRACKS)` siempre, así que sembrar dos veces
    anunciaba "45 pistas sembradas" las dos veces. La idempotencia funcionaba;
    el mensaje mentía. Un operador no podía distinguir "sembrado" de "ya
    estaba", ni notaría el día que un conflicto se tragase el lote entero.
    """
    primero = await seed_demo_catalog(dev_env)
    assert primero.wrote_rows is True

    segundo = await seed_demo_catalog(dev_env)
    assert segundo.wrote_rows is False

    # Los recuentos describen el lote y no cambian; lo que cambia es la
    # afirmación sobre si se escribió.
    assert segundo.tracks == primero.tracks


async def test_el_reset_se_niega_si_la_cascada_tocaria_filas_ajenas(
    test_db_env: Settings, dev_env: Settings
) -> None:
    """Hallazgo D de la auditoría de seguridad de M6.

    El reset borra por marca, pero las relaciones caen por `ON DELETE CASCADE`.
    Una pista **real** colocada en un álbum de demostración perdía su fila de
    `album_track` sin que nadie la hubiera sembrado -- y el reset no tiene
    guarda de entorno, así que es alcanzable en una instancia real.

    Se construye exactamente ese cruce: una pista propia, no marcada como demo,
    puesta en un álbum del lote.
    """
    await seed_demo_catalog(dev_env)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    pista_ajena = uuid.uuid4()
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artista_demo = (
                    await connection.execute(
                        text(
                            "SELECT entity_id FROM demo_catalog_row "
                            "WHERE entity_type = 'artist' AND batch_id = :batch_id "
                            "LIMIT 1"
                        ),
                        {"batch_id": BATCH_ID},
                    )
                ).scalar_one()
                await connection.execute(
                    text(
                        "INSERT INTO track (id, title, title_normalized, "
                        "primary_artist_id, duration_ms_canonical, isrc, "
                        "version_type, explicitness, version_label, "
                        "remaster_year, is_official_audio, variant_key, "
                        "normalizer_version, merged_into_id, created_at) "
                        "VALUES (:id, 'Ajena', 'ajena', :artist, 180000, NULL, "
                        "'original', 'unknown', '', NULL, true, :vk, 1, NULL, now())"
                    ),
                    {"id": pista_ajena, "artist": artista_demo, "vk": "vk-ajena"},
                )
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album, :track, 9, 99)"
                    ),
                    {"album": ALBUM_GLASS_ORBIT, "track": pista_ajena},
                )
    finally:
        await engine.dispose()

    with pytest.raises(DemoSeedResetWouldTouchForeignRowsError):
        await reset_demo_catalog(test_db_env)

    # Y no ha borrado nada: la negativa es antes del primer DELETE.
    counts = await _catalog_row_counts(test_db_env)
    assert counts["track"] > 1
    assert counts["demo_catalog_row"] > 0


@pytest.mark.parametrize(
    ("tabla", "columna", "entidad"),
    [
        ("track_like", "track_id", TRACK_HALCYON_DRIFT),
        ("saved_album", "album_id", ALBUM_GLASS_ORBIT),
        ("followed_artist", "artist_id", ARTIST_MIDNIGHT_FERRIS),
    ],
)
async def test_el_reset_se_niega_si_un_usuario_dio_like_guardo_o_siguio_algo_de_la_demo(
    test_db_env: Settings, dev_env: Settings, tabla: str, columna: str, entidad: uuid.UUID
) -> None:
    """Auditoría H3 de M10: esas tablas referencian el catálogo con `RESTRICT`.

    Sin ellas en la guarda, el borrado saltaba con un `IntegrityError` genérico
    en mitad de la transacción en vez de con la negativa explicada.
    """
    await seed_demo_catalog(dev_env)
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    await create_user(
        test_db_env,
        NewUser(
            username=nombre, email=f"{nombre}@example.test", password=_PASSWORD, role=Role.LISTENER
        ),
        TEST_KEYRING,
    )
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    f"INSERT INTO {tabla} (user_id, {columna}) "
                    "SELECT id, :entidad FROM app_user WHERE username = :nombre"
                ),
                {"entidad": entidad, "nombre": nombre},
            )

        with pytest.raises(DemoSeedResetWouldTouchForeignRowsError) as negativa:
            await reset_demo_catalog(test_db_env)

        assert tabla in str(negativa.value)
        assert (await _catalog_row_counts(test_db_env))["demo_catalog_row"] > 0
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f"DELETE FROM {tabla} WHERE {columna} = :entidad"), {"entidad": entidad})
        await engine.dispose()
