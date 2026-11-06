"""Migración `0006_catalog` contra PostgreSQL real (M6 §7 paso 2).

Lo que no se puede fingir con un motor falso: las restricciones `CHECK`, la
clave primaria de `album_track` (`(album_id, track_id)` + `UNIQUE
(album_id, disc_no, track_no)`, ver el docstring de la migración) y los
permisos reales de los tres roles. Mismo estilo que `test_permissions_schema.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"
_UNIQUE_VIOLATION = "23505"

_CATALOG_TABLES = (
    "artist",
    "album",
    "track",
    "album_track",
    "track_artist",
    "audio_asset",
    "track_asset",
    "demo_catalog_row",
)

# Lo que `melora_app` puede leer: las siete de catálogo y medios, **no** la
# marca de desarrollo (m6-catalog.md §2.4). La diferencia entre las dos tuplas
# es exactamente el privilegio que sobraba.
_APP_READABLE_TABLES = tuple(
    table for table in _CATALOG_TABLES if table != "demo_catalog_row"
)

#: Las tres que `melora_worker` **sí** alcanza desde M13, y por qué cada una.
#:
#: En M6 no alcanzaba ninguna, y el motivo era simple: no tenía nada que hacer
#: con el catálogo. M13 le da trabajo, así que el límite se mueve -- pero sólo
#: hasta aquí. ADR-0004 §7.1 le prohíbe **las tablas privadas**, y estas tres
#: son compartidas (D-03), así que el criterio del ADR se respeta.
#:
#: - `track`: la duración canónica, para comprobar que el audio obtenido
#:   corresponde a la pista (ADR-0005 §8, última fila).
#: - `audio_asset` y `track_asset`: lo que publica. Es literalmente su trabajo.
#:
#: `track_recording` también, por el `video_id`, pero no está en esta tupla
#: porque es de matching y no de catálogo.
#: `artist` desde la 0046: el evaluador de M23a pesa los artistas seguidos, y por
#: eso necesita su nombre.
_WORKER_READABLE_TABLES = ("track", "audio_asset", "track_asset", "artist")

#: Las que le siguen estando cerradas, y es la mitad que importa de la prueba:
#: el worker no tiene nada que hacer en álbumes, relaciones ni en la marca de
#: desarrollo, y seguir comprobándolo es lo que evita que los `GRANT` de M13 y
#: de la 0046 se conviertan en un `GRANT` a todo.
_WORKER_FORBIDDEN_TABLES = tuple(
    table
    for table in _CATALOG_TABLES
    if table not in (*_WORKER_READABLE_TABLES, "album", "album_track")
)

#: `album` desde la 0047 (M23b S13b, ADR-0036 punto 15), pero **sólo por columnas**: el generador de
#: «Because you played» elige álbumes del catálogo de un artista y sus similares. Es catálogo compartido,
#: no datos privados. Lee `id`, `primary_artist_id` y `release_type`; el resto (título, fechas, edición)
#: no lo necesita y sigue cerrado.
#: `album_track` desde la 0053 (M23c S11d), también por columnas: las posiciones, para sembrar la radio de un
#: álbum. Qué columnas exactamente lo comprueba `test_migration_0053.py`.
_WORKER_ALBUM_COLUMNS = ("id", "primary_artist_id", "release_type")
_WORKER_ALBUM_CLOSED_COLUMNS = ("title", "title_normalized", "release_date", "edition", "total_tracks", "created_at")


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


async def _insert_artist(connection: AsyncConnection, *, name: str = "Test Artist") -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :name_normalized, NULL, 1, :now)"
        ),
        {
            "id": artist_id,
            "name": name,
            "name_normalized": name.lower(),
            "now": datetime.now(timezone.utc),
        },
    )
    return artist_id


async def _insert_album(
    connection: AsyncConnection, artist_id: uuid.UUID, *, title: str = "Test Album"
) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, :title, :title_normalized, :artist_id, :release_date, "
            "'album', 'standard', NULL, 1, :now)"
        ),
        {
            "id": album_id,
            "title": title,
            "title_normalized": title.lower(),
            "artist_id": artist_id,
            "release_date": date(2020, 1, 1),
            "now": datetime.now(timezone.utc),
        },
    )
    return album_id


async def _insert_track(
    connection: AsyncConnection, artist_id: uuid.UUID, *, title: str = "Test Track"
) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :title_normalized, :artist_id, 200000, NULL, "
            "'original', 'explicit', '', NULL, true, :variant_key, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "title": title,
            "title_normalized": title.lower(),
            "artist_id": artist_id,
            "variant_key": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def test_las_ocho_tablas_existen(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            for table in _CATALOG_TABLES:
                exists = await connection.scalar(
                    text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table}"}
                )
                assert exists is True, f"falta la tabla {table}"
    finally:
        await engine.dispose()


async def test_album_track_permite_la_misma_pista_en_dos_albumes(
    test_db_env: Settings,
) -> None:
    """La relación N:M deliberada de ADR-0001 §2: original + recopilatorio."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                original = await _insert_album(connection, artist_id, title="Original")
                recopilatorio = await _insert_album(connection, artist_id, title="Greatest Hits")
                track_id = await _insert_track(connection, artist_id)
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album_id, :track_id, 1, 1)"
                    ),
                    {"album_id": original, "track_id": track_id},
                )
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album_id, :track_id, 1, 5)"
                    ),
                    {"album_id": recopilatorio, "track_id": track_id},
                )
            count = await connection.scalar(
                text("SELECT count(*) FROM album_track WHERE track_id = :track_id"),
                {"track_id": track_id},
            )
    finally:
        await engine.dispose()

    assert count == 2


async def test_album_track_no_permite_la_misma_pista_dos_veces_en_el_mismo_album(
    test_db_env: Settings,
) -> None:
    """La clave primaria `(album_id, track_id)`: como mucho una posición por álbum."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                album_id = await _insert_album(connection, artist_id)
                track_id = await _insert_track(connection, artist_id)
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album_id, :track_id, 1, 1)"
                    ),
                    {"album_id": album_id, "track_id": track_id},
                )
            with pytest.raises(DBAPIError) as excinfo:
                async with connection.begin():
                    await connection.execute(
                        text(
                            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                            "VALUES (:album_id, :track_id, 1, 2)"
                        ),
                        {"album_id": album_id, "track_id": track_id},
                    )
            assert excinfo.value.orig.sqlstate == _UNIQUE_VIOLATION
    finally:
        await engine.dispose()


async def test_album_track_no_permite_dos_pistas_en_la_misma_posicion(
    test_db_env: Settings,
) -> None:
    """`UNIQUE (album_id, disc_no, track_no)`: como mucho una pista por posición."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                album_id = await _insert_album(connection, artist_id)
                primera = await _insert_track(connection, artist_id, title="Primera")
                segunda = await _insert_track(connection, artist_id, title="Segunda")
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:album_id, :track_id, 1, 1)"
                    ),
                    {"album_id": album_id, "track_id": primera},
                )
            with pytest.raises(DBAPIError) as excinfo:
                async with connection.begin():
                    await connection.execute(
                        text(
                            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                            "VALUES (:album_id, :track_id, 1, 1)"
                        ),
                        {"album_id": album_id, "track_id": segunda},
                    )
            assert excinfo.value.orig.sqlstate == _UNIQUE_VIOLATION
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("release_type", "not_a_real_type"),
        ("edition", "not_a_real_edition"),
    ],
)
async def test_album_rechaza_enumeraciones_fuera_del_check(
    test_db_env: Settings, column: str, value: str
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
            release_type = value if column == "release_type" else "album"
            edition = value if column == "edition" else "standard"
            with pytest.raises(DBAPIError) as excinfo:
                async with connection.begin():
                    await connection.execute(
                        text(
                            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                            "release_date, release_type, edition, total_tracks, "
                            "normalizer_version, created_at) "
                            "VALUES (:id, 'x', 'x', :artist_id, NULL, :release_type, :edition, "
                            "NULL, 1, :now)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "artist_id": artist_id,
                            "release_type": release_type,
                            "edition": edition,
                            "now": datetime.now(timezone.utc),
                        },
                    )
            assert excinfo.value.orig.sqlstate == _CHECK_VIOLATION
    finally:
        await engine.dispose()


@pytest.mark.parametrize("table", _APP_READABLE_TABLES)
async def test_melora_app_puede_leer_el_catalogo_y_los_medios(
    test_db_env: Settings, table: str
) -> None:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(f"SELECT count(*) FROM {table}"))
    finally:
        await engine.dispose()


async def test_melora_app_no_puede_escribir_catalogo(test_db_env: Settings) -> None:
    """M6 §2.4: `melora_app` sirve, no reescribe catálogo. Desde `0022`
    (ADR-0020 §1.2) puede **insertar** (materializar una pista) pero no
    actualizar; el `INSERT` ya no es la operación prohibida.
    """
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        text(
                            "UPDATE artist SET name = 'x' WHERE id = :id"
                        ),
                        {"id": uuid.uuid4()},
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_app_no_puede_leer_la_marca_de_demostracion(
    test_db_env: Settings,
) -> None:
    """`demo_catalog_row` no es catálogo ni medios, y el rol que sirve
    peticiones no la lee (m6-catalog.md §2.4).

    Estuvo concedida, y era un privilegio sin consumidor: ningún endpoint la
    lee, `melora_app` es el rol alcanzable desde HTTP, y la tabla es la marca
    de la que depende la guarda 2 de la semilla. Con lectura, cualquier
    consulta demasiado amplia desde ese rol podría enumerar qué filas del
    catálogo son datos de demostración. Lo encontraron por separado la revisión
    de código y la auditoría de seguridad de M6.
    """
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(
                        text("SELECT 1 FROM demo_catalog_row")
                    )
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


@pytest.mark.parametrize("table", _WORKER_FORBIDDEN_TABLES)
async def test_melora_worker_sigue_sin_poder_leer_el_resto_del_catalogo(
    test_db_env: Settings, table: str
) -> None:
    """ADR-0004 §7.1: al worker se le cierran las tablas que no usa.

    En M6 eran **todas**, porque el worker no tenía nada que hacer con el
    catálogo. M13 le da trabajo -- publicar un asset y enlazarlo a su pista --
    y el límite se mueve lo justo: `track`, `audio_asset` y `track_asset`. El
    resto sigue cerrado, y comprobarlo es lo que evita que ese movimiento se
    convierta en barra libre la próxima vez que al worker le falte un dato.
    """
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text(f"SELECT 1 FROM {table}"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


@pytest.mark.parametrize("table", _WORKER_READABLE_TABLES)
async def test_melora_worker_alcanza_lo_que_necesita_para_publicar(
    test_db_env: Settings, table: str
) -> None:
    """La contraprueba. Sin ella, lo de arriba se cumpliría no concediendo nada
    y el worker no podría publicar un asset, que es su único trabajo.
    """
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(f"SELECT 1 FROM {table}"))
    finally:
        await engine.dispose()


@pytest.mark.parametrize("column", _WORKER_ALBUM_COLUMNS)
async def test_melora_worker_lee_de_album_solo_las_columnas_concedidas(
    test_db_env: Settings, column: str
) -> None:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(f"SELECT {column} FROM album"))
    finally:
        await engine.dispose()


@pytest.mark.parametrize("column", _WORKER_ALBUM_CLOSED_COLUMNS)
async def test_melora_worker_no_lee_el_resto_de_columnas_de_album(
    test_db_env: Settings, column: str
) -> None:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text(f"SELECT {column} FROM album"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


#: Lo que el worker escribe desde la 0047 (ADR-0036 punto 15): el generador de mixes corre en el
#: worker y materializa pistas desde allí, con actor de sistema. Todas son tablas compartidas
#: del catálogo; ninguna es privada (ADR-0004 §7.1).
_WORKER_NEW_WRITES = (
    ("artist", "INSERT"),
    ("track", "INSERT"),
    ("track_artist", "INSERT"),
    ("musicbrainz_lookup", "INSERT"),
    ("track_recording", "INSERT"),
    ("artwork", "INSERT"),
    ("artwork_source", "INSERT"),
    ("ytm_background_budget", "SELECT"),
    ("ytm_background_budget", "UPDATE"),
)

#: Lo que el worker NO recibe aunque el generador toque esas tablas: A-2 de la auditoría de M23b.
_WORKER_NEW_DENIED = (
    ("track_recording", "UPDATE"),
    ("artwork", "UPDATE"),
    ("artwork_source", "UPDATE"),
    ("ytm_background_budget", "INSERT"),
    ("ytm_background_budget", "DELETE"),
)


@pytest.mark.parametrize(("table", "privilege"), _WORKER_NEW_WRITES)
async def test_melora_worker_puede_escribir_lo_que_materializar_necesita(
    test_db_env: Settings, table: str, privilege: str
) -> None:
    """Positiva: sin estos permisos el generador no podría materializar una pista.

    Se pregunta al servidor con la conexión del propio worker, que es lo que de verdad
    decide el privilegio efectivo.
    """
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                granted = await connection.scalar(
                    text("SELECT has_table_privilege(current_user, :t, :p)"),
                    {"t": f"public.{table}", "p": privilege},
                )
                assert granted is True
    finally:
        await engine.dispose()


async def test_melora_worker_actualiza_solo_artwork_id_de_track(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                column = await connection.scalar(
                    text(
                        "SELECT has_column_privilege(current_user, 'public.track', 'artwork_id', 'UPDATE')"
                    )
                )
                other = await connection.scalar(
                    text(
                        "SELECT has_column_privilege(current_user, 'public.track', 'title', 'UPDATE')"
                    )
                )
                assert column is True
                assert other is False
    finally:
        await engine.dispose()


async def test_melora_worker_no_puede_leer_track_artist(test_db_env: Settings) -> None:
    """Escribe la relación pista-artista pero no la lee: ninguna sentencia de materializar lo pide."""
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("SELECT 1 FROM track_artist"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_worker_no_puede_borrar_un_asset(
    test_db_env: Settings,
) -> None:
    """Un asset cuyo fichero desaparece se marca `missing`, no se borra
    (ADR-0004 §3): la identidad y los datos privados sobreviven y la pista
    puede volver a adquirirse. Así que el worker tiene `UPDATE` y no `DELETE`.
    """
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("DELETE FROM audio_asset"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


@pytest.mark.parametrize(("table", "privilege"), _WORKER_NEW_DENIED)
async def test_melora_worker_no_recibe_permisos_de_mas_en_la_0047(
    test_db_env: Settings, table: str, privilege: str
) -> None:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                granted = await connection.scalar(
                    text("SELECT has_table_privilege(current_user, :t, :p)"),
                    {"t": f"public.{table}", "p": privilege},
                )
                assert granted is False
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("table", "column", "expected"),
    [
        ("artwork", "id", True),
        ("artwork", "kind", False),
        ("artwork", "blurhash", False),
        ("artwork_source", "artwork_id", True),
        ("artwork_source", "provider", True),
        ("artwork_source", "source_url_canonical", True),
        ("artwork_source", "state", False),
        ("artwork_source", "id", False),
    ],
)
async def test_melora_worker_lee_de_artwork_solo_las_columnas_concedidas(
    test_db_env: Settings, table: str, column: str, expected: bool
) -> None:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                if expected:
                    await connection.execute(text(f"SELECT {column} FROM {table}"))
                else:
                    with pytest.raises(DBAPIError) as excinfo:
                        await connection.execute(text(f"SELECT {column} FROM {table}"))
                    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    finally:
        await engine.dispose()


async def test_melora_app_solo_lee_user_id_y_demand_de_mix_generation_state_y_puede_borrar(
    test_db_env: Settings,
) -> None:
    """`user_id` desde 0047 y `demand` desde 0052 (M23c S10, «Go to radio»); el resto del estado sigue
    cerrado, y `not_before` es el que la ruta de radios estuvo a punto de necesitar (I-S10)."""
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text("SELECT user_id, demand FROM mix_generation_state"))
            async with connection.begin():
                with pytest.raises(DBAPIError) as excinfo:
                    await connection.execute(text("SELECT not_before FROM mix_generation_state"))
                assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
            async with connection.begin():
                granted = await connection.scalar(
                    text(
                        "SELECT has_table_privilege(current_user, 'public.mix_generation_state', "
                        "'DELETE')"
                    )
                )
                assert granted is True
    finally:
        await engine.dispose()
